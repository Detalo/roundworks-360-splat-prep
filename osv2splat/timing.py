"""How long the steps of a run take: measuring, learning and estimating.

- a run records each step's seconds and the amounts it worked on (frames, images, pairs)
- an estimate = built-in rate per amount × this computer's learned factor (median of its last runs)
- runs are kept in ~/.osv2splat/timings.jsonl; each project gets colmap/timings.json and a text
  summary to pass on, with the computer's hardware
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .tools import CONFIG_DIR, IS_MAC, IS_WIN, utf8

HISTORY = CONFIG_DIR / "timings.jsonl"
LEARN_FROM = 5          # last runs per step whose factor counts
MAP_EXPONENT = 1.3      # mapping grows faster than the image count
KEYPOINTS = 6000        # keypoints per image of a textured scene; matching time grows with their square

# Built-in rates, seconds per unit, for a computer's first run (later runs learn its own factor).
# "cpu": M1 MacBook Air (8 cores), COLMAP without CUDA (290 images at 1600 px). "gpu": Ryzen 7 5800X + RTX 3060 12 GB,
# COLMAP's CUDA build (three timing reports: 462 dark images, 918 images of a furnished room).
# Retuned with the timing reports of 1.3.0-beta.1 and beta.9 (942 images on the RTX 3060, 264 on the M1).
# Units: decode = per decoded video frame and megapixel (every frame / by movement: every frame of the
# range, since ffmpeg decodes them all); write/features = per output image and megapixel;
# matching = per image pair; mapping and pose check = fixed + per image^MAP_EXPONENT.
RATES = {
    "decode": {"keyframes": {"cpu": 0.0046, "gpu": 0.0012}, "every": {"cpu": 0.0019, "gpu": 0.0008}},
    # per frame of the range: M1 VideoToolbox 0.00048, RTX 3060 0.00046; cpu scaled like "every" (not measured)
    "decode_source": {"cpu": 0.0011, "gpu": 0.00047},
    "write": 0.007,
    "frames_fixed": 3.0,   # decoder test, mask and view setup
    "features": {"cpu": 0.08, "gpu": 0.017},
    "matching": {"cpu": 0.0173, "gpu": 0.0099},   # at KEYPOINTS per image
    "loop_per_image": 0.3,    # loop search: looking each image up in the vocabulary tree (M1 CPU, 390 images)
    # global mapping runs mostly on the CPU, so the same rate (M1: 48 and 44 s for 264 images; RTX 3060 run:
    # 590 s for 942 images with 10,000 keypoints each, older ones far less: it depends on the scene)
    "mapping": {"global": {"cpu": 0.03, "gpu": 0.03}, "incremental": {"cpu": 0.05, "gpu": 0.05}},
    "mapping_fixed": 3.0,
    "posecheck": 0.02,        # per image^MAP_EXPONENT: placing again and triangulating grow with the model
    "other": 1.0,
    "other_per_image": 0.01,   # model export grows with the model
}
# how far off an estimate may be, as (low, high) factors; mapping may fall back and run twice
SPREAD = {"frames": (0.85, 1.2), "features": (0.85, 1.25), "matching": (0.8, 1.3),
          "mapping": (0.75, 2.5), "posecheck": (0.8, 1.5), "other": (0.7, 1.5)}
FRAME_STEPS = ("frames",)
COLMAP_STEPS = ("features", "matching", "mapping", "posecheck", "other")


# ---- measuring

_local = threading.local()


class Recorder:
    """- the steps of one run, in order: name, seconds, amounts, device; and the one running now"""
    def __init__(self):
        self.steps: list[dict] = []
        self.facts: dict = {}
        self.now: tuple | None = None   # (step, perf_counter at its start)

    def add(self, name, seconds, **units):
        self.steps.append({"step": name, "seconds": round(float(seconds), 2), **units})
        self.now = None


def begin_step(name):
    """- a step starts now (for the time left while it runs)"""
    rec = current()
    if rec is not None:
        rec.now = (name, time.perf_counter())


def begin() -> Recorder:
    """- start recording for the current thread (one run)"""
    _local.rec = Recorder()
    return _local.rec


def use(rec: Recorder):
    """- record into rec from the current thread (a job thread)"""
    _local.rec = rec


def current() -> Recorder | None:
    return getattr(_local, "rec", None)


@contextmanager
def step(name, **units):
    """- time a block; the yielded dict can take amounts learned inside the block"""
    extra = dict(units)
    t0 = time.perf_counter()
    try:
        yield extra
    finally:
        rec = current()
        if rec is not None:
            rec.add(name, time.perf_counter() - t0, **extra)


def facts(**kv):
    """- facts about the run that the summary shows (decoder, COLMAP device, input size, …)"""
    rec = current()
    if rec is not None:
        rec.facts.update(kv)


# ---- hardware

_hw = None


def _cmd(args, timeout=10):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, **utf8())
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _ram_gb():
    try:
        if IS_MAC:
            return round(int(_cmd(["sysctl", "-n", "hw.memsize"])) / 2**30)
        if IS_WIN:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 2**30)
        with open("/proc/meminfo") as f:
            return round(int(f.readline().split()[1]) / 2**20)
    except (OSError, ValueError, AttributeError):
        return None


def _cpu_name():
    if IS_MAC:
        return _cmd(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor()
    if IS_WIN:
        out = _cmd(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"], 20)
        return out.splitlines()[0].strip() if out else (os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor())
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor()


def _gpu():
    from .gpu import _smi, nvidia_info
    nv = nvidia_info()
    if nv:
        mem = ""
        smi = _smi()
        if smi:
            out = _cmd([smi, "--query-gpu=memory.total", "--format=csv,noheader"])
            mem = out.splitlines()[0].strip() if out else ""
        return {"name": nv["name"], "memory": mem, "driver": nv.get("driver"), "compute": nv.get("cc")}
    if IS_MAC:
        out = _cmd(["system_profiler", "SPDisplaysDataType"], 20)
        name = re.search(r"Chipset Model:\s*(.+)", out)
        cores = re.search(r"Total Number of Cores:\s*(\d+)", out)
        if name:
            return {"name": name.group(1).strip() + (f" ({cores.group(1)}-core GPU)" if cores else "")}
    return {}


def hardware() -> dict:
    """- this computer, for the summary and to keep learned factors apart per computer (cached)"""
    global _hw
    if _hw is None:
        os_name = f"macOS {platform.mac_ver()[0]}" if IS_MAC else f"{platform.system()} {platform.release()}"
        hw = {"os": os_name, "cpu": _cpu_name(), "threads": os.cpu_count(), "ram_gb": _ram_gb(), "gpu": _gpu()}
        key = "|".join([hw["os"].split()[0], hw["cpu"] or "", str(hw["threads"]), hw["gpu"].get("name", "")])
        hw["id"] = hashlib.sha1(key.encode()).hexdigest()[:10]
        _hw = hw
    return _hw


# ---- estimating

def _kind(dev):
    """- 'cpu' or 'gpu' from a decoder name (videotoolbox, cuda, …) or a COLMAP device"""
    return "cpu" if dev in ("cpu", "0", None, False, "") else "gpu"


def built_in(name, u) -> float:
    """- seconds the built-in rates give for one step with amounts u"""
    if name == "frames":
        kind = _kind(u.get("decoder"))
        if u.get("mode") != "keyframes" and u.get("source"):
            decode = u["source"] * u["in_mp"] * RATES["decode_source"][kind]
        else:   # keyframes, or a run recorded before the source frames were noted
            decode = u["decoded"] * u["in_mp"] * RATES["decode"]["keyframes" if u.get("mode") == "keyframes" else "every"][kind]
            # frames added in turns are decoded from the keyframe before them
            decode += (u.get("extra_source") or 0) * u["in_mp"] * RATES["decode_source"][kind]
        return RATES["frames_fixed"] + decode + u["images"] * u["out_mp"] * RATES["write"]
    if name == "features":
        return u["images"] * u["out_mp"] * RATES["features"][_kind(u.get("device"))]
    if name == "matching":
        # before a run the keypoints are unknown: assume a textured scene (dark or plain ones match faster)
        kp = (u.get("keypoints") or KEYPOINTS) / KEYPOINTS
        search = u["images"] * RATES["loop_per_image"] if u.get("matcher") == "loop" else 0.0
        return u["pairs"] * RATES["matching"][_kind(u.get("device"))] * kp * kp + search
    if name == "mapping":
        rate = RATES["mapping"].get(u.get("mapper"), RATES["mapping"]["global"])[_kind(u.get("device"))]
        return RATES["mapping_fixed"] + rate * u["images"] ** MAP_EXPONENT
    if name == "posecheck":
        return u["images"] ** MAP_EXPONENT * RATES["posecheck"]
    if name == "other":
        return RATES["other"] + RATES["other_per_image"] * u.get("images", 0)
    return 0.0


def _history():
    try:
        lines = HISTORY.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-500:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def learned() -> dict:
    """- per step and device kind: this computer's actual/built-in factor and how many runs taught it"""
    me = hardware()["id"]
    ratios: dict[tuple, list] = {}
    for run in _history():
        if run.get("machine") != me:
            continue
        for s in run.get("steps", []):
            # against today's built-in rates, so a factor stays right when the rates are tuned
            try:
                pred = built_in(s["step"], s)
            except (KeyError, TypeError):
                continue
            if s.get("reused"):
                continue   # features taken over from the last run say nothing about speed
            if pred > 0.5 and s.get("seconds"):
                key = (s["step"], _kind(s.get("device") or s.get("decoder")))
                ratios.setdefault(key, []).append(s["seconds"] / pred)
    out = {}
    for key, r in ratios.items():
        last = sorted(r[-LEARN_FROM:])
        out[key] = {"factor": last[len(last) // 2], "runs": len(r)}
    return out


def plan_steps(u: dict) -> list[dict]:
    """- the steps a run will do, each with its expected seconds (built-in rate × learned factor)
    u: stages, frames, images, decoded, mode, decoder, in_mp, out_mp, pairs, device, mapper, pose_check"""
    learn = learned()
    steps = []
    if "extract" in u["stages"]:
        steps.append({"stage": "frames", "step": "frames", "u": {**u, "device": u.get("decoder")}})
    if "colmap" in u["stages"]:
        names = ["features", "matching", "mapping"] + (["posecheck"] if u.get("pose_check", True) else []) + ["other"]
        steps += [{"stage": "colmap", "step": n, "u": dict(u)} for n in names]
    for s in steps:
        lk = learn.get((s["step"], _kind(s["u"].get("device"))))
        s["factor"] = lk["factor"] if lk else 1.0
        s["learned"] = bool(lk) or s["step"] == "other"
        s["est"] = built_in(s["step"], s["u"]) * s["factor"]
    return steps


def estimate(u: dict) -> dict:
    """- seconds (low, high) for Frames and COLMAP from the planned amounts and options"""
    out = {}
    steps = plan_steps(u)
    for s in steps:
        lo, hi = SPREAD[s["step"]]
        a, b = out.get(s["stage"], (0.0, 0.0))
        out[s["stage"]] = (a + s["est"] * lo, b + s["est"] * hi)
    return {"frames": out.get("frames"), "colmap": out.get("colmap"), "learned": all(s["learned"] for s in steps),
            "disk": disk_need(u)}


# where each COLMAP step sits in the COLMAP stage's progress bar (see run_colmap)
SPANS = {"frames": (0.0, 1.0), "features": (0.0, 0.35), "matching": (0.36, 0.6), "mapping": (0.6, 0.98),
         "posecheck": (0.98, 1.0), "other": (0.98, 1.0)}


def remaining(steps: list[dict], rec: Recorder, progress: dict) -> float | None:
    """- seconds left in a running job, adapting as it goes
    - steps already done in this run show how far off the plan is: later steps of the same
      stage are scaled by that (damped), and matching uses the keypoints features really found
    - the running step blends the plan with its own progress (more of the progress the further it is)
    progress: stage key ("extract"/"colmap") -> 0..1 of that stage"""
    if not steps:
        return None
    done = {s["step"]: s for s in rec.steps}
    ratios: dict[str, list] = {}
    for s in steps:
        d = done.get(s["step"])
        if d and s["step"] != "other":
            est = built_in(s["step"], {**s["u"], **d}) * s["factor"]
            if est > 1:
                ratios.setdefault(s["stage"], []).append(d["seconds"] / est)
    kp = (done.get("features") or {}).get("keypoints")
    left = 0.0
    now = time.perf_counter()
    for s in steps:
        if s["step"] in done:
            continue
        r = ratios.get(s["stage"])
        k = 1.0
        if r:
            import math
            k = max(0.25, min(4.0, math.exp(sum(math.log(x) for x in r) / len(r)))) ** 0.6
        uu = {**s["u"], "keypoints": kp} if s["step"] == "matching" and kp else s["u"]
        est = built_in(s["step"], uu) * s["factor"] * k
        if rec.now and rec.now[0] == s["step"]:
            elapsed = now - rec.now[1]
            a, b = SPANS[s["step"]]
            p = progress.get("extract" if s["stage"] == "frames" else "colmap", 0.0)
            frac = max(0.0, min(1.0, (p - a) / (b - a))) if b > a else 0.0
            by_plan = max(est - elapsed, 0.0)
            if frac > 0.05:
                by_progress = elapsed / frac - elapsed
                left += frac * by_progress + (1 - frac) * by_plan
            else:
                left += by_plan if by_plan > 0 else elapsed * 0.25
        else:
            left += est
    return left


# ---- disk space

# bytes per output image, measured on a 290-image run at 1600 px (Park, both lenses);
# JPEGs +18 % since 1.4.0 (full colour resolution, 4:4:4; 320 D-Log M images); database: with the kept features copy
DISK = {"jpeg_per_mp": 0.52e6, "database": 1.8e6, "model": 0.3e6, "splat": 1.6e9}


def disk_need(u: dict) -> float:
    """- bytes a run writes into its project folder (images, COLMAP database and model, trainer output)"""
    need = 0.0
    if "extract" in u["stages"]:
        need += u["images"] * u["out_mp"] * DISK["jpeg_per_mp"]
    if "colmap" in u["stages"]:
        need += u["images"] * (DISK["database"] + DISK["model"])
    if "train" in u["stages"]:
        need += DISK["splat"]   # Brush saves halfway and at the end, several hundred MB each
    return need


def disk_free(project: str) -> float | None:
    """- free bytes on the drive the project folder is (or will be) on"""
    import shutil
    p = Path(project).expanduser() if project else None
    while p is not None and not p.exists():
        p = p.parent if p.parent != p else None
    if p is None:
        return None
    try:
        return float(shutil.disk_usage(p).free)
    except OSError:
        return None


# ---- saving and the summary

def save(project: Path, rec: Recorder, version: str, opts: dict, ok: bool) -> dict:
    """- keep the run for learning and write the project's timings.json + timings.txt"""
    hw = hardware()
    for s in rec.steps:
        try:
            s["built_in"] = round(built_in(s["step"], s), 2)
        except (KeyError, TypeError):
            s["built_in"] = None
    run = {"when": time.strftime("%Y-%m-%d %H:%M"), "version": version, "machine": hw["id"], "ok": ok,
           "hardware": hw, "facts": rec.facts, "steps": rec.steps,
           "options": {k: opts.get(k) for k in ("frame_source", "fps", "preset", "lenses", "size",
                                                 "matcher", "mapper", "colmap_device", "pose_check")}}
    if ok and rec.steps:
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with open(HISTORY, "a", encoding="utf-8") as f:
                f.write(json.dumps(run) + "\n")
        except OSError:
            pass
    run["text"] = summary(run)
    try:
        (project / "colmap").mkdir(parents=True, exist_ok=True)
        (project / "colmap" / "timings.json").write_text(json.dumps(run, indent=1))
        (project / "timings.txt").write_text(run["text"] + "\n", encoding="utf-8")
    except OSError:
        pass
    return run


def clock(sec):
    sec = int(round(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


LABELS = {"frames": "Frames", "features": "Features", "matching": "Matching", "loop": "Loop search",
          "mapping": "Mapping", "posecheck": "Pose check", "other": "Other COLMAP", "train": "Training start"}


def _amount(s):
    st = s["step"]
    n = lambda v: f"{int(v):,}"  # noqa: E731
    if st == "frames":
        return (f"{n(s['decoded'])} decoded ({s.get('mode', '?')}, {s.get('decoder', '?')}), "
                f"{n(s['images'])} images written")
    if st == "features":
        kp = f", {n(s['keypoints'])} keypoints each" if s.get("keypoints") else ""
        return f"{n(s['images'])} images at {s.get('size', '?')} px{kp}, {s.get('device', '?')}"
    if st == "matching":
        return f"{n(s['pairs'])} pairs ({s.get('matcher', '?')}), {s.get('device', '?')}"
    if st == "mapping":
        att = s.get("attempts", 1)
        return f"{n(s['images'])} images, {s.get('mapper', '?')}" + (f", {att} attempts" if att > 1 else "")
    if st == "posecheck":
        return f"{n(s['images'])} images"
    return ""


def summary(run) -> str:
    """- plain text to copy and pass on: computer, input, every step with its time"""
    hw, fa = run["hardware"], run["facts"]
    gpu = hw.get("gpu") or {}
    g = gpu.get("name", "no GPU found")
    if gpu.get("memory"):
        g += f", {gpu['memory']}"
    if gpu.get("driver"):
        g += f", driver {gpu['driver']}"
    lines = [f"Roundworks {run['version']} – run timings ({run['when']}){'' if run['ok'] else ' – run did not finish'}",
             f"Computer: {hw['os']} · {hw['cpu']} ({hw['threads']} threads) · "
             f"{hw['ram_gb'] or '?'} GB RAM · {g}"]
    if fa.get("colmap"):
        lines.append(f"COLMAP: {fa['colmap']}")
    if fa.get("input"):
        lines.append(f"Input: {fa['input']}")
    o = run["options"]
    lines.append("Settings: " + ", ".join(f"{k}={v}" for k, v in o.items() if v not in (None, "")))
    lines.append("")
    w = max([len(LABELS.get(s["step"], s["step"])) for s in run["steps"]] + [5])
    total = 0.0
    for s in run["steps"]:
        total += s["seconds"]
        lines.append(f"{LABELS.get(s['step'], s['step']):<{w}}  {clock(s['seconds']):>7}  {_amount(s)}")
    lines.append(f"{'Total':<{w}}  {clock(total):>7}")
    return "\n".join(lines)
