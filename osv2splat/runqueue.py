"""A queue of runs (Frames + COLMAP) that start one after another, e.g. overnight.

- entries are kept in ~/.osv2splat/queue.json (masks as PNG next to it), so a restart keeps them
- a worker thread starts the next waiting entry whenever no run is going
- cancelling a queued run pauses the queue; Resume carries on with the next entry
- every entry gets its own project folder: a folder another entry or an existing project uses
  gets _2, _3, … appended
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

from .tools import CONFIG_DIR

QUEUE_FILE = CONFIG_DIR / "queue.json"
MASK_DIR = CONFIG_DIR / "queue_masks"
STAGES = ["extract", "colmap"]   # training starts a program and does not wait, so it stays out

_lock = threading.Lock()
_state = {"entries": [], "paused": False}
_worker = None


def _load():
    try:
        data = json.loads(QUEUE_FILE.read_text())
    except (OSError, ValueError):
        return
    _state["entries"] = data.get("entries", [])
    _state["paused"] = bool(data.get("paused"))
    for e in _state["entries"]:
        if e["status"] == "running":   # the app was closed during it
            e["status"] = "interrupted"
            e["message"] = "The app was closed during this run."


def _save():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        QUEUE_FILE.write_text(json.dumps({"entries": _state["entries"], "paused": _state["paused"]}, indent=1))
    except OSError:
        pass


def _folder_free(project: Path, skip_id=None) -> bool:
    taken = {e["project"] for e in _state["entries"] if e["id"] != skip_id and e["status"] in ("waiting", "running")}
    if str(project) in taken:
        return False
    return not project.exists() or not any(project.iterdir())


def _unique(project: Path) -> Path:
    if _folder_free(project):
        return project
    for n in range(2, 1000):
        cand = project.with_name(f"{project.name}_{n}")
        if _folder_free(cand):
            return cand
    raise ValueError("Could not find a free project folder name.")


def snapshot():
    with _lock:
        return {"entries": [dict(e) for e in _state["entries"]], "paused": _state["paused"]}


def add(path, project, opts, mask_png: bytes | None, units, label, extra_png: bytes | None = None):
    """- queue one run; returns the entry (with the project folder it will really use)"""
    with _lock:
        # adding to a project's frames needs that very folder; everything else gets its own
        folder = Path(project).expanduser() if opts.get("append") else _unique(Path(project).expanduser())
        e = {"id": uuid.uuid4().hex[:8], "path": path, "project": str(folder),
             "options": {**opts, "stages": STAGES}, "units": units, "label": label,
             "status": "waiting", "message": "", "job": None, "added": time.time(), "seconds": None}
        if mask_png:
            MASK_DIR.mkdir(parents=True, exist_ok=True)
            (MASK_DIR / f"{e['id']}.png").write_bytes(mask_png)
            e["mask"] = True
        if extra_png:
            MASK_DIR.mkdir(parents=True, exist_ok=True)
            (MASK_DIR / f"{e['id']}_colmap.png").write_bytes(extra_png)
            e["mask_colmap"] = True
        _state["entries"].append(e)
        _save()
    return e


def _drop_masks(entry_id):
    for n in (f"{entry_id}.png", f"{entry_id}_colmap.png"):
        (MASK_DIR / n).unlink(missing_ok=True)


def remove(entry_id):
    with _lock:
        e = next((x for x in _state["entries"] if x["id"] == entry_id), None)
        if e is None:
            return
        if e["status"] == "running":
            raise ValueError("This run is going now: cancel it first.")
        _state["entries"].remove(e)
        _drop_masks(entry_id)
        _save()


def clear_finished():
    with _lock:
        for e in [x for x in _state["entries"] if x["status"] not in ("waiting", "running")]:
            _state["entries"].remove(e)
            _drop_masks(e["id"])
        _save()


def set_paused(paused: bool):
    with _lock:
        _state["paused"] = paused
        _save()


def _next_waiting():
    return next((e for e in _state["entries"] if e["status"] == "waiting"), None)


def _tick(jobs, start_job, get_info, decode_png):
    """- start the next entry when nothing runs; follow the entry that runs"""
    with _lock:
        running = next((e for e in _state["entries"] if e["status"] == "running"), None)
        if running is not None:
            job = jobs.get(running["job"])
            st = job.state["status"] if job else "error"
            if st == "running":
                return
            running["status"] = {"done": "done", "cancelled": "cancelled"}.get(st, "error")
            running["message"] = (job.state.get("error") or "") if job else "The run was lost."
            running["seconds"] = round(time.time() - job.state["started"]) if job else None
            if st == "cancelled":
                _state["paused"] = True   # a cancel means "stop for now", not "skip to the next one"
            _save()
            return
        if _state["paused"] or any(j.state["status"] == "running" for j in jobs.values()):
            return
        e = _next_waiting()
        if e is None:
            return
        try:
            info = get_info(e["path"])
            mask = None
            if e.get("mask"):
                mask = decode_png((MASK_DIR / f"{e['id']}.png").read_bytes())
            extra = None
            if e.get("mask_colmap"):
                extra = decode_png((MASK_DIR / f"{e['id']}_colmap.png").read_bytes())
            job = start_job(info.path, Path(e["project"]), e["options"], mask, e.get("units"), extra)
        except Exception as ex:  # noqa: BLE001 - a broken entry must not stop the queue
            e["status"] = "error"
            e["message"] = str(ex)
            _save()
            return
        e["status"] = "running"
        e["job"] = job.id
        e["message"] = ""
        _save()


def start_worker(jobs, start_job, get_info, decode_png):
    """- load the saved queue and work through it in the background"""
    global _worker
    if _worker is not None:
        return
    _load()

    def loop():
        while True:
            try:
                _tick(jobs, start_job, get_info, decode_png)
            except Exception:  # noqa: BLE001 - keep the worker alive
                pass
            time.sleep(2)
    _worker = threading.Thread(target=loop, daemon=True)
    _worker.start()
