"""Which GPU paths work on this machine.

- video: hardware decoders are tried on the real file; the first that delivers frames wins
- frames stay on the GPU until after the fps filter, then each lens is downloaded;
  without an explicit hw output format ffmpeg silently decodes on the CPU
- COLMAP: GPU only with a CUDA build, an NVIDIA GPU and a new enough GPU generation
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time

from .tools import IS_MAC, IS_WIN, find_tool, tool_env, utf8

# name -> (input options, label)
DECODERS = {
    "videotoolbox": (["-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld"], "Apple VideoToolbox"),
    "cuda": (["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"], "NVIDIA NVDEC"),
    "d3d11va": (["-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11"], "Direct3D 11 (any GPU)"),
    "qsv": (["-hwaccel", "qsv", "-hwaccel_output_format", "qsv"], "Intel Quick Sync"),
    "vaapi": (["-hwaccel", "vaapi", "-hwaccel_output_format", "vaapi"], "VA-API"),
    "cpu": ([], "CPU (software)"),
}

_lock = threading.Lock()
_decoder_cache: dict = {}
_nvidia = None
_colmap_cache: dict = {}


def candidates():
    """- hardware decoders to try on this system, CPU last"""
    if IS_MAC:
        order = ["videotoolbox"]
    elif IS_WIN:
        order = ["cuda", "d3d11va", "qsv"]
    else:
        order = ["cuda", "vaapi", "qsv"]
    return order + ["cpu"]


def hwaccels_in_ffmpeg():
    """- hardware decoders this ffmpeg build knows"""
    ff = find_tool("ffmpeg")
    if not ff:
        return set()
    try:
        r = subprocess.run([ff, "-hide_banner", "-hwaccels"], capture_output=True, timeout=20, **utf8())
        return {l.strip() for l in r.stdout.splitlines()[1:] if l.strip()}
    except (OSError, subprocess.TimeoutExpired):
        return set()


def lens_chain(decoder, stream, fps_filter, bit_depth):
    """- ffmpeg filter for one lens, up to (not including) hstack"""
    if decoder == "cpu":
        return f"[0:{stream}]{fps_filter.rstrip(',')}" if fps_filter else f"[0:{stream}]null"
    sw = "p010le" if bit_depth > 8 else "nv12"
    return f"[0:{stream}]{fps_filter}hwdownload,format={sw}"


# COLMAP's official CUDA builds (4.2.1 for Windows: CUDA 13.2, CMAKE_CUDA_ARCHITECTURES=all-major)
# contain GPU code for compute capability 7.5 (Turing) up to 12.0 (Blackwell). Older cards such as
# Pascal (6.x, e.g. Quadro P1000, GTX 10xx) or Volta (7.0) get "no kernel image is available":
# COLMAP then exits 0 but finds no features. CUDA 13 also needs driver 580 or newer.
COLMAP_MIN_CC = 7.5
CUDA13_MIN_DRIVER = 580

# COLMAP 4.0.4 is the last Windows CUDA build on CUDA 12 (12.9.1, all-major), so it still holds
# GPU code for Pascal and Volta. On such cards features and matching run with it, mapping with the
# tested COLMAP (4.0.4 lacks options the mapping uses). Tested on a Quadro P1000 (6.1).
OLD_GPU_COLMAP = "4.0.4"
OLD_GPU_MIN_CC = 6.0
CUDA12_MIN_DRIVER = 576


def old_gpu_colmap_wanted():
    """- True on Windows with a Pascal or Volta card and a driver new enough for CUDA 12.9"""
    nv = nvidia_info()
    cc = nv.get("cc")
    drv = _num((nv.get("driver") or "").split(".")[0])
    return bool(IS_WIN and cc is not None and OLD_GPU_MIN_CC <= cc < COLMAP_MIN_CC
                and drv is not None and drv >= CUDA12_MIN_DRIVER)


def old_gpu_colmap():
    """- colmap.exe of the installed COLMAP 4.0.4 when this card needs it, else None"""
    if not old_gpu_colmap_wanted():
        return None
    from .install import OLD_GPU_DIR
    exe = OLD_GPU_DIR / "bin" / "colmap.exe"
    return str(exe) if exe.is_file() else None


def _smi():
    smi = shutil.which("nvidia-smi")
    if not smi and IS_WIN:
        for c in (r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
            if os.path.exists(c):
                return c
    return smi


def nvidia_info():
    """- name, compute capability and driver of the first NVIDIA GPU, or {} (cached)"""
    global _nvidia
    if _nvidia is not None:
        return _nvidia
    info = {}
    smi = _smi()
    if smi:
        for query in ("name,compute_cap,driver_version", "name,driver_version"):  # old drivers lack compute_cap
            try:
                r = subprocess.run([smi, f"--query-gpu={query}", "--format=csv,noheader"],
                                   capture_output=True, timeout=15, **utf8())
            except (OSError, subprocess.TimeoutExpired):
                break
            if r.returncode != 0 or not r.stdout.strip():
                continue
            parts = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
            info["name"] = parts[0]
            info["cc"] = _num(parts[1]) if len(parts) == 3 else None
            info["driver"] = parts[-1]
            break
    _nvidia = info
    return info


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def nvidia_gpu():
    """- name of the first NVIDIA GPU, or ''"""
    return nvidia_info().get("name", "")


def nvidia_usable_for_colmap():
    """- (usable, reason); unknown compute capability counts as usable (CPU fallback catches it)"""
    nv = nvidia_info()
    if not nv:
        return False, "no NVIDIA GPU found"
    cc = nv.get("cc")
    if cc is not None and cc < COLMAP_MIN_CC:
        return False, (f"{nv['name']} has compute capability {cc:g}; COLMAP's CUDA build needs "
                       f"{COLMAP_MIN_CC:g} or newer (Turing, RTX 20 / GTX 16 series and later)")
    return True, ""


def nvidia_label():
    """- short GPU text for the Programs list and the setup check"""
    nv = nvidia_info()
    if not nv:
        return ""
    bits = [nv["name"]]
    if nv.get("cc") is not None:
        bits.append(f"compute {nv['cc']:g}")
    if nv.get("driver"):
        bits.append(f"driver {nv['driver']}")
    ok, _ = nvidia_usable_for_colmap()
    return ", ".join(bits) + ("" if ok else " (too old for COLMAP's GPU code)")


def colmap_gpu():
    """- (version line, build has CUDA, will use the GPU, reason), cached per path"""
    path = find_tool("colmap")
    if not path:
        return "", False, False, "COLMAP not found"
    if path in _colmap_cache:
        return _colmap_cache[path]
    res = _colmap_gpu(path)
    _colmap_cache[path] = res
    return res


def _colmap_gpu(path):
    exe, env = tool_env("colmap", path)
    try:
        r = subprocess.run([exe, "version"], capture_output=True, timeout=30, env=env, **utf8())
        out = (r.stdout + r.stderr).strip().splitlines()
        line = next((l for l in out if "COLMAP" in l), out[0] if out else "")
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return "", False, False, "COLMAP did not start"
    has_cuda = bool(re.search(r"with CUDA", line)) or ("CUDA" in line and "without" not in line)
    nv = nvidia_gpu()
    usable, why = nvidia_usable_for_colmap()
    if nv and not usable and old_gpu_colmap():
        return line, has_cuda, True, (f"Features and matching run on the GPU ({nv}) with COLMAP {OLD_GPU_COLMAP}, "
                                      "the last build with code for this card; mapping runs on the CPU.")
    if has_cuda and nv and not usable:
        return line, True, False, f"COLMAP runs on the CPU: {why}."
    if has_cuda and nv:
        drv = _num((nvidia_info().get("driver") or "").split(".")[0])
        if drv is not None and drv < CUDA13_MIN_DRIVER:
            return line, True, True, (f"COLMAP tries the GPU ({nv}), but driver {nvidia_info()['driver']} may be too old "
                                      f"for its CUDA 13 build (needs {CUDA13_MIN_DRIVER}+); if it fails it switches to the CPU.")
        return line, True, True, f"COLMAP runs on the GPU ({nv})."
    if has_cuda:
        return line, True, False, "This COLMAP build supports CUDA, but no NVIDIA GPU was found, so it runs on the CPU."
    if nv:
        return line, False, False, (f"An NVIDIA GPU ({nv}) is present, but this COLMAP build has no CUDA. "
                                    "Install the CUDA build of COLMAP to use it.")
    if IS_MAC:
        return line, False, False, "COLMAP has no GPU support on macOS, so features and matching run on the CPU."
    return line, False, False, "No NVIDIA GPU found, so COLMAP runs on the CPU."


def pick_decoder(info, log=None):
    """- best working decoder for this codec, bit depth and size (cached)"""
    key = (info.codec, info.bit_depth, info.lenses[0].width)
    with _lock:
        if key in _decoder_cache:
            return _decoder_cache[key]
    ff = find_tool("ffmpeg")
    available = hwaccels_in_ffmpeg()
    chosen = "cpu"
    for name in candidates():
        if name != "cpu" and name not in available:
            continue
        ok, secs = _try_decoder(ff, info, name)
        if log:
            log(f"Decoder test {DECODERS[name][1]}: {'ok' if ok else 'not usable'}" + (f" ({secs:.1f} s)" if ok else ""))
        if ok:
            chosen = name
            break
    with _lock:
        _decoder_cache[key] = chosen
    return chosen


def _try_decoder(ff, info, name):
    """- (works, seconds): decode two small frames with this decoder"""
    from .extract import ffmpeg_cmd  # local import: extract imports this module
    t = min(1.0, max(0.0, info.duration / 2))
    cmd = ffmpeg_cmd(info, t, None, None, None, decoder=name, frames=2, scale=(640, 320))
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        return False, 0.0
    return r.returncode == 0 and len(r.stdout) >= 640 * 320 * 3, time.time() - t0


def decoder_label(name):
    return DECODERS.get(name, DECODERS["cpu"])[1]
