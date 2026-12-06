"""Anonymous debug report of a run, to send in when something goes wrong or is slow.

- holds: Roundworks and program versions, the computer (OS, CPU, RAM, GPU), the settings,
  what the frames stage made, the timings, the run's result and its full log
- leaves out: paths, folder and file names, user and computer names, e-mail addresses.
  Known ones (project, recording, home folder, user, computer) get a named placeholder,
  any other path becomes <path>
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
import statistics
import time
from pathlib import Path

from . import __version__

LOG_FILE = "run_log.json"   # in the project's colmap folder: the last run's log, read by the report

# shortcut: an unknown path with spaces keeps what follows the first space; known paths are replaced whole
_WIN_PATH = re.compile(r"(?<![\w<])[A-Za-z]:[\\/][^\s\"'<>|,;)\]]*")
_UNC_PATH = re.compile(r"\\\\[^\s\"'<>|,;)\]]+")
_UNIX_PATH = re.compile(r"(?<![\w.<>/])/(?:Users|home|Volumes|mnt|media|private|tmp|var|opt|root|run|srv|data)"
                        r"(?:/[^\s\"'<>|,;)\]]*)?")
_FILE_URL = re.compile(r"file:/+[^\s\"'<>]*")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _variants(p: str) -> set[str]:
    """- a path as it may appear: as given, with / or \\, without a trailing separator"""
    p = str(p).rstrip("\\/")
    return {p, p.replace("\\", "/"), p.replace("/", "\\"), p.replace("\\", "\\\\")} if p else set()


class Anonymiser:
    """- replaces user-specific text; build once per report, then call on every piece of text"""

    def __init__(self, project: Path | None = None, sources=(), extra=()):
        named: list[tuple[str, str]] = []
        if project:
            named += [(v, "<project>") for v in _variants(project)]
            named.append((Path(project).name, "<project>"))
        for i, s in enumerate(sources):
            tag = "<recording>" if len(sources) == 1 else f"<recording {i + 1}>"
            sp = Path(s)
            named += [(v, tag) for v in _variants(s)]
            named += [(v, "<recording folder>") for v in _variants(sp.parent)]
            if sp.stem and len(sp.stem) > 2:
                named += [(sp.name, tag), (sp.stem, tag)]
        from .install import TOOLS_DIR
        named += [(v, "<tools>") for v in _variants(TOOLS_DIR)]
        named += [(v, "<roundworks>") for v in _variants(Path(__file__).resolve().parents[1])]
        named += [(v, "<home>") for v in _variants(Path.home())]
        for e in extra:
            named += [(v, "<path>") for v in _variants(e)]
        names = set()
        for get in (getpass.getuser, platform.node, socket.gethostname):
            try:
                names.add(get())
            except Exception:  # noqa: BLE001 - a missing name just isn't replaced
                pass
        names |= {os.environ.get(k, "") for k in ("USERNAME", "USER", "COMPUTERNAME", "HOSTNAME", "USERDOMAIN")}
        # too short names would replace parts of ordinary words
        self.names = sorted({n for n in names if n and len(n) >= 3}, key=len, reverse=True)
        self.named = sorted({(a, b) for a, b in named if a and len(a) >= 3}, key=lambda x: len(x[0]), reverse=True)

    def __call__(self, text: str) -> str:
        text = str(text)
        for a, b in self.named:
            text = text.replace(a, b)
        text = _FILE_URL.sub("<path>", text)
        text = _UNC_PATH.sub("<path>", text)
        text = _WIN_PATH.sub("<path>", text)
        text = _UNIX_PATH.sub("<path>", text)
        text = _EMAIL.sub("<email>", text)
        for n in self.names:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])", "<user>", text, flags=re.IGNORECASE)
        return text


def save_log(project: Path, state: dict):
    """- keep the run's log in the project, so a report can still be made after a restart"""
    try:
        (project / "colmap").mkdir(parents=True, exist_ok=True)
        keep = {k: state.get(k) for k in ("status", "error", "stages", "result", "started", "log")}
        (project / "colmap" / LOG_FILE).write_text(json.dumps(keep, default=str))
    except OSError:
        pass


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _settings(opts: dict) -> dict:
    """- the run's options without paths: a LUT file only says that one was used"""
    out = {}
    for k, v in (opts or {}).items():
        if k in ("lut",):
            out[k] = "own .cube file" if v else ""
        elif isinstance(v, str) and (os.sep in v or "/" in v or "\\" in v):
            out[k] = "<path>" if v else ""
        else:
            out[k] = v
    return out


def _frames(meta: dict) -> list[str]:
    fr = meta.get("frames") or []
    lines = [f"kind: {meta.get('kind')}, frames: {meta.get('count')}, views per frame: {len(meta.get('views') or [])}"]
    for i, s in enumerate(meta.get("sources") or []):
        lines.append(f"recording {i + 1}: {s.get('start')} s to {s.get('end')} s")
    views = meta.get("views") or []
    if views:
        lines.append("views: " + ", ".join(f"{v.get('name')} (yaw {v.get('yaw')}, pitch {v.get('pitch')}, "
                                           f"fov {v.get('fov')}, {v.get('size')} px)" for v in views))
    sharp = [f["sharpness"] for f in fr if isinstance(f.get("sharpness"), (int, float))]
    if sharp:
        lines.append(f"sharpness: min {min(sharp):.0f}, median {statistics.median(sharp):.0f}, max {max(sharp):.0f}")
    turns = sum(1 for f in fr if f.get("turn"))
    swapped = sum(1 for f in fr if "keyframe" in f)
    if turns or swapped:
        lines.append(f"added in turns: {turns}, blurred keyframes replaced: {swapped}")
    if fr:
        # time:sharpness per frame; t = added in a turn, k = replaced a blurred keyframe
        lines.append("frames (time:sharpness): " + ", ".join(
            f"{f.get('time', 0):.2f}:{f.get('sharpness', 0):.0f}" + ("t" if f.get("turn") else "")
            + ("k" if "keyframe" in f else "") for f in fr[:600]) + (" …" if len(fr) > 600 else ""))
    return lines


def _computer() -> list[str]:
    from .gpu import nvidia_info, old_gpu_colmap
    from .timing import hardware
    hw = hardware()
    nv = nvidia_info()
    lines = [f"OS: {hw.get('os')} ({platform.machine()}), Python {platform.python_version()}",
             f"CPU: {hw.get('cpu')} ({hw.get('threads')} threads), RAM: {hw.get('ram_gb')} GB"]
    g = hw.get("gpu") or {}
    if g:
        lines.append("GPU: " + ", ".join(f"{k} {v}" for k, v in g.items() if v not in (None, "")))
    if nv:
        lines.append(f"NVIDIA: compute capability {nv.get('cc')}, driver {nv.get('driver')}"
                     + (", COLMAP 4.0.4 helper installed" if old_gpu_colmap() else ""))
    lines.append(f"computer id (anonymous, for the learned speed): {hw.get('id')}")
    return lines


def _programs() -> list[str]:
    from . import versions
    from .gpu import colmap_gpu
    from .tools import find_tool
    lines = []
    for key in ("ffmpeg", "colmap", "brush", "lichtfeld"):
        found = bool(find_tool(key))
        v = versions.installed(key) if found and key != "lichtfeld" else ""
        lines.append(f"{key}: " + ((v or "found") if found else "not found"))
    line, cuda, gpu, note = colmap_gpu()
    lines.append(f"COLMAP: {line or '?'}; CUDA build: {cuda}; GPU used: {gpu}. {note}")
    return lines


def build(project: Path | None, job_state: dict | None = None) -> str:
    """- the report as text, anonymised"""
    project = Path(project) if project else None
    work = project / "colmap" if project else None
    proj = _read_json(project / "project.json") if project else None
    meta = _read_json(work / "views.json") if work else None
    run = job_state or (_read_json(work / LOG_FILE) if work else None) or {}
    timings = _read_json(work / "timings.json") if work else None
    opts = (proj or {}).get("options") or {}
    sources = [s.get("path") for s in (meta or {}).get("sources") or [] if s.get("path")]
    if proj and proj.get("source") and proj["source"] not in sources:
        sources.append(proj["source"])
    anon = Anonymiser(project, sources, extra=[opts.get("lut")] if opts.get("lut") else ())

    out = ["Roundworks debug report",
           f"Roundworks {__version__}, made {time.strftime('%Y-%m-%d %H:%M')}",
           "Anonymised: paths, folder and file names, user and computer names are replaced by <…>.",
           "Please look through it before sending it.", ""]

    def section(title, lines):
        out.append(f"== {title}")
        out.extend(lines)
        out.append("")

    section("Computer", _computer())
    section("Programs", _programs())
    if run:
        stages = ", ".join(f"{s.get('key')} {s.get('status')}" + (f" ({s['seconds']} s)" if s.get("seconds") is not None else "")
                           for s in run.get("stages") or [])
        lines = [f"status: {run.get('status')}", f"stages: {stages}"]
        if run.get("error"):
            lines.append(f"error: {run['error']}")
        res = dict(run.get("result") or {})
        if isinstance(res.get("colmap"), dict):
            res["colmap"] = {k: v for k, v in res["colmap"].items() if k != "report"}   # the drawing data
        lines.append("result: " + json.dumps(res, default=str))
        section("Run", lines)
    else:
        section("Run", ["no run log found for this project (runs before 1.3.0 kept none)"])
    if opts:
        section("Settings", [json.dumps(_settings(opts), default=str)])
    if meta:
        section("Frames", _frames(meta))
    if timings:
        section("Timings", [timings.get("text") or ""])
    pc = _read_json(work / "posecheck.json") if work else None
    if pc:
        keep = {k: v for k, v in pc.items() if not isinstance(v, (list, dict)) or k in ("summary", "removed", "replaced")}
        section("Pose check", [json.dumps(keep, default=str)[:4000]])
    log = run.get("log") or []
    section("Log", [f"{e.get('t', 0):>7.1f}  {'  ' if e.get('v') else ''}{e.get('msg', '')}" for e in log]
            or ["(empty)"])
    return anon("\n".join(out))
