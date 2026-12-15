"""Runs of the pipeline: Frames -> COLMAP -> Training.

- one job at a time, in a background thread; the UI polls its state
- options are checked here, at the trust boundary for /api/run and /api/plan
- a run only writes into new, empty or own project folders
"""
from __future__ import annotations

import json
import math
import threading
import time
import traceback
import uuid
from pathlib import Path

import cv2
import numpy as np

from . import __version__, timing, trainers
from .colmap_run import run_colmap
from .extract import ALIGN_MARGIN, Cancelled, extract
from .osv import probe
from .tools import imwrite

STAGES = [("extract", "Frames"), ("colmap", "COLMAP"), ("train", "Training")]


class Job:
    """- one run: stages, progress, log, cancel flag"""
    def __init__(self, osv_path: str, project: Path, opts: dict, eq_mask: np.ndarray | None, units=None,
                 eq_extra: np.ndarray | None = None):
        self.id = uuid.uuid4().hex[:8]
        self.osv_path = osv_path
        self.project = project
        self.opts = opts
        self.eq_mask = eq_mask      # training mask (255 = keep)
        self.eq_extra = eq_extra    # masked for COLMAP only (255 = keep), or None
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.state = {
            "id": self.id, "status": "running", "project": str(project),
            "stages": [{"key": k, "label": l, "status": "pending", "progress": 0.0, "message": ""}
                       for k, l in STAGES if k in opts["stages"]],
            "current": None, "log": [], "error": None, "result": {}, "started": time.time(),
        }
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.rec = timing.Recorder()
        try:
            # the time-left display; training only starts a program, so it is not counted
            self.plan = timing.plan_steps(units) if units else []
        except Exception:  # noqa: BLE001 - an estimate must never stop a run
            self.plan = []

    # ---- state helpers
    def _stage(self, key):
        return next(s for s in self.state["stages"] if s["key"] == key)

    def log(self, msg, verbose=False):
        with self.lock:
            self.state["log"].append({"t": round(time.time() - self.state["started"], 1),
                                      "msg": str(msg), "v": verbose})
            log = self.state["log"]
            if len(log) > 4000:
                # drop the oldest tool output first: Roundworks' own messages are what a report needs
                tool = [i for i, e in enumerate(log) if e["v"]]
                drop = set(tool[:len(log) - 3000]) if len(tool) >= len(log) - 3000 else set(range(len(log) - 3000))
                self.state["log"] = [e for i, e in enumerate(log) if i not in drop]
        if not verbose:
            print(f"[{self.id}] {msg}", flush=True)

    def progress_for(self, key):
        def cb(frac, msg):
            with self.lock:
                s = self._stage(key)
                s["progress"] = round(float(frac), 4)
                s["message"] = msg
        return cb

    def snapshot(self, since=0):
        """- copy of the state for the UI, with the log from line `since` on"""
        with self.lock:
            st = dict(self.state)
            st["log"] = self.state["log"][since:]
            st["log_total"] = len(self.state["log"])
            st["stages"] = [dict(s) for s in self.state["stages"]]
            st["elapsed"] = round(time.time() - self.state["started"], 1)
            if st["status"] == "running" and self.plan:
                try:
                    prog = {s["key"]: (1.0 if s["status"] == "done" else s["progress"]) for s in st["stages"]}
                    left = timing.remaining(self.plan, self.rec, prog)
                    st["left"] = round(left) if left is not None else None
                except Exception:  # noqa: BLE001 - never break polling for a display value
                    st["left"] = None
            return st

    def start(self):
        self.thread.start()
        return self

    # ---- run
    def _run(self):
        timing.use(self.rec)
        try:
            self.project.mkdir(parents=True, exist_ok=True)
            (self.project / "colmap").mkdir(exist_ok=True)
            (self.project / "project.json").write_text(json.dumps(
                {"source": self.osv_path, "options": self.opts}, indent=1))
            if self.eq_mask is not None:
                imwrite(self.project / "colmap" / "mask_equirect.png", self.eq_mask)
            if self.eq_extra is not None:
                imwrite(self.project / "colmap" / "mask_colmap_only_equirect.png", self.eq_extra)
            info = probe(self.osv_path) if "extract" in self.opts["stages"] else None
            for key, _ in STAGES:
                if key not in self.opts["stages"]:
                    continue
                with self.lock:
                    self.state["current"] = key
                    self._stage(key)["status"] = "running"
                t0 = time.time()
                res = self._do(key, info)
                with self.lock:
                    s = self._stage(key)
                    s["status"] = "done"
                    s["progress"] = 1.0
                    s["seconds"] = round(time.time() - t0)
                    self.state["result"][key] = res
            self._save_timings(True)
            with self.lock:
                self.state["status"] = "done"
                self.state["current"] = None
        except Cancelled:
            self._save_timings(False)
            self._fail("cancelled", "Cancelled.")
        except Exception as e:  # noqa: BLE001 - surface every failure to the UI
            self.log(traceback.format_exc(), verbose=True)
            self._save_timings(False)
            self._fail("error", str(e))
        finally:
            from .debugreport import save_log
            with self.lock:
                save_log(self.project, self.state)

    def _save_timings(self, ok):
        """- timing summary for the UI and the project; only finished runs teach the estimates"""
        if not self.rec.steps:
            return
        try:
            run = timing.save(self.project, self.rec, __version__, self.opts, ok)
        except Exception:  # noqa: BLE001 - timings must never break a run
            self.log(traceback.format_exc(), verbose=True)
            return
        with self.lock:
            self.state["timings"] = {"text": run["text"], "steps": run["steps"]}

    def _fail(self, status, msg):
        with self.lock:
            cur = self.state["current"]
            if cur:
                self._stage(cur)["status"] = "error" if status == "error" else "cancelled"
            self.state["status"] = status
            self.state["error"] = msg
        self.log(msg)

    def _do(self, key, info):
        if key == "extract":
            meta = extract(info, self.project, self.opts, self.eq_mask,
                           self.progress_for("extract"), self.log, self.cancel, self.eq_extra)
            return {"frames": meta["count"], "views": len(meta["views"]),
                    "images": meta["count"] * len(meta["views"])}
        if key == "colmap":
            return run_colmap(self.project, self.opts, self.progress_for("colmap"), self.log, self.cancel)
        if key == "train":
            trainer = self.opts.get("trainer", "brush")
            proc = trainers.launch(trainer, self.project, int(self.opts.get("steps", 30000)), self.log,
                                   int(self.opts.get("max_res") or 0), bool(self.opts.get("measure_quality")))
            self.progress_for("train")(1.0, f"{trainer} started (PID {proc.pid}). Training continues there.")
            return {"trainer": trainer, "pid": proc.pid}
        raise ValueError(key)


JOBS: dict[str, Job] = {}
_start_lock = threading.Lock()
KEEP_JOBS = 5  # finished jobs kept for the UI; each holds its mask and log

CHOICES = {
    "frame_source": ("auto", "keyframes", "every", "motion"),
    "preset": ("light", "standard", "dense"),
    "lenses": ("both", "front", "back"),
    "colour": ("dji", "normal", "dlog", "custom"),
    "mapper": ("global", "incremental"),
    "matcher": ("sequential", "loop", "exhaustive"),
    "colmap_device": ("auto", "cpu"),
    "trainer": ("brush", "lichtfeld"),
}


def _num(opts, key, lo, hi, integer=False, default=None, label=None):
    v = opts.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError(f"{label or key}: not a number.")
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{label or key}: not a number.") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{label or key} must be between {lo:g} and {hi:g}.")
    return int(round(v)) if integer else v


def check_options(opts, duration=None, video_fps=None):
    """- check and clamp run/plan options; raises ValueError with a readable message"""
    if not isinstance(opts, dict):
        raise ValueError("Options are missing.")
    o = dict(opts)
    o["fps"] = _num(o, "fps", 0.01, video_fps or 120, default=1, label="Frames per second")
    o["candidates"] = _num(o, "candidates", 1, 10, True, 3, "Pick sharpest of")
    o["size"] = _num(o, "size", 256, 4096, True, 1600, "Image size")
    o["min_keep"] = _num(o, "min_keep", 0, 1, default=0.3)
    o["align_margin"] = _num(o, "align_margin", 0, 20, default=ALIGN_MARGIN, label="Margin for COLMAP")
    o["steps"] = _num(o, "steps", 100, 1_000_000, True, 30000, "Steps")
    o["max_res"] = _num(o, "max_res", 0, 16384, True, 0, "Training resolution")
    dur = duration if duration else 1e9
    for k, label in (("start", "Start"), ("end", "End")):
        if o.get(k) is not None:
            o[k] = min(max(0.0, _num(o, k, -1e9, 1e9, label=label)), dur)
    if o.get("start") is not None and o.get("end") is not None and o["end"] <= o["start"]:
        raise ValueError("End must be after start.")
    for k, allowed in CHOICES.items():
        if o.get(k) not in (None, "") and o[k] not in allowed:
            raise ValueError(f"{k}: unknown choice {o[k]!r}.")
    if not isinstance(o.get("pose_check", True), bool):
        raise ValueError("pose_check: must be true or false.")
    if not isinstance(o.get("measure_quality", False), bool):
        raise ValueError("measure_quality: must be true or false.")
    if not isinstance(o.get("append", False), bool):
        raise ValueError("append: must be true or false.")
    stages = o.get("stages", [])
    if not isinstance(stages, list) or not set(stages) <= {k for k, _ in STAGES}:
        raise ValueError("Unknown stage.")
    return o


def project_is_ours(project: Path) -> bool:
    """- True for a new, empty or own project folder, whose output may be replaced"""
    if not project.exists():
        return True
    if not project.is_dir():
        return False
    if not any(project.iterdir()):
        return True
    return (project / "project.json").is_file() or (project / "colmap" / "views.json").is_file()


def start_job(osv_path, project, opts, eq_mask, units=None, eq_extra=None):
    """- start a run; refuses foreign folders and a second run at the same time"""
    project = Path(project)
    if not str(project).strip() or not project.is_absolute():
        raise ValueError("Choose a project folder (a full path).")
    if not project_is_ours(project):
        raise ValueError(f"{project} already contains other files. Choose an empty folder or a project folder "
                         "made by Roundworks: a run replaces its images and masks folders.")
    with _start_lock:
        if any(j.state["status"] == "running" for j in JOBS.values()):
            raise RuntimeError("A run is already in progress.")
        done = [k for k, j in JOBS.items() if j.state["status"] != "running"]
        for k in done[:max(0, len(done) - KEEP_JOBS + 1)]:
            del JOBS[k]
        job = Job(osv_path, project, opts, eq_mask, units, eq_extra)
        JOBS[job.id] = job
    return job.start()
