"""Setup check: python -m osv2splat.check [recording.OSV]

- prints programs, GPU, working video decoders and decode speed
- meant for a new machine (e.g. first start on Windows) before a long run
"""
from __future__ import annotations

import platform
import subprocess
import sys
import time

from . import __version__
from .gpu import candidates, colmap_gpu, decoder_label, hwaccels_in_ffmpeg, nvidia_label, nvidia_usable_for_colmap, _try_decoder
from .tools import find_tool, platform_name, tool_status


def line(ok, label, text):
    mark = {True: "ok  ", False: "FAIL", None: "--  "}[ok]
    print(f"  [{mark}] {label:<18} {text}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    print(f"Roundworks {__version__} setup check")
    print(f"  {platform.system()} {platform.release()} · Python {platform.python_version()} · {platform.machine()}\n")
    problems = 0

    print("Programs")
    st = tool_status()
    for key in ("ffmpeg", "ffprobe", "colmap"):
        t = st[key]
        line(t["found"], t["label"], t["path"] or "not found (required)")
        problems += not t["found"]
    for key in ("brush", "lichtfeld"):
        t = st[key]
        line(t["found"] or None, t["label"], t["path"] or "not found (optional)")
    if platform_name() == "mac" and not st["lichtfeld"]["found"]:
        print("         LichtFeld Studio needs an NVIDIA GPU; on macOS use Brush.")

    print("\nGPU")
    nv = nvidia_label()
    line((nvidia_usable_for_colmap()[0] or None) if nv else None, "NVIDIA GPU", nv or "none found")
    if st["colmap"]["found"]:
        ver, cuda, use, note = colmap_gpu()
        line(True if use else None, "COLMAP", ver)
        print(f"         {note}")
    hw = sorted(hwaccels_in_ffmpeg())
    line(bool(hw) or None, "ffmpeg hwaccels", ", ".join(hw) or "none")

    if argv:
        from .osv import probe
        print(f"\nFile {argv[0]}")
        try:
            info = probe(argv[0])
        except Exception as e:  # noqa: BLE001
            line(False, "Read file", str(e))
            return 1
        L = info.lenses[0]
        line(True, "Video", f"{info.duration:.1f} s, {'' if info.kind == 'video' else '2 x '}{L.width}x{L.height}, {info.codec} {info.bit_depth}-bit, {info.fps:.0f} fps")
        line(info.calibrated or None, "Lens calibration", "read from the file" if info.calibrated else "not found, using a generic model")
        ff = find_tool("ffmpeg")
        chosen = None
        for name in candidates():
            if name != "cpu" and name not in hw:
                continue
            ok, _ = _try_decoder(ff, info, name)
            line(ok, decoder_label(name), "works" if ok else "not usable for this file")
            if ok and not chosen:
                chosen = name
        print("\nDecode speed (5 s of video, both lenses, 2 frames per second)")
        for name in dict.fromkeys([chosen, "cpu"]):
            secs = _bench(info, name)
            line(secs is not None, decoder_label(name),
                 f"{secs:.1f} s  ({5 / secs:.2f}x real time)" if secs else "failed")
        print(f"\nThe tool will decode with: {decoder_label(chosen)}")

    print("\nResult:", "ready" if not problems else f"{problems} required program(s) missing")
    return 1 if problems else 0


def _bench(info, decoder):
    """- seconds to decode 5 s of video at 2 frames per second, or None"""
    from .extract import ffmpeg_cmd
    t = min(5.0, max(0.0, info.duration - 6))
    cmd = ffmpeg_cmd(info, t, t + 5, 2, None, decoder=decoder)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return time.time() - t0 if r.returncode == 0 else None


if __name__ == "__main__":
    sys.exit(main())
