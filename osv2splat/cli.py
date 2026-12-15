"""Command line: python -m osv2splat.cli INPUT.OSV OUTPUT_DIR [options]

- same pipeline as the app, without the mask painter
- mask: equirect PNG (white = keep) or --mask-bottom DEG
"""
from __future__ import annotations

import argparse
import sys
import time

import cv2
import numpy as np

from .pipeline import start_job
from .tools import imread


def bottom_mask(deg, W=2048, H=1024):
    """- equirect mask that ignores everything more than deg below the horizon"""
    m = np.full((H, W), 255, np.uint8)
    rows = int(H * (1 - (90 - deg) / 180))  # latitude below -(90-deg)
    m[rows:] = 0
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(description="OSV -> frames -> COLMAP -> Gaussian splat")
    ap.add_argument("osv")
    ap.add_argument("project")
    ap.add_argument("--fps", type=float, default=1.0)
    ap.add_argument("--frame-source", default="auto", choices=["auto", "keyframes", "every", "motion"],
                    help="auto: keyframes up to the keyframe rate (without those taken while standing still, "
                         "with the camera's motion data), every frame above; keyframes: all keyframes; every: "
                         "sharpest of N; motion: by how the camera moved, from every frame (slower; fast turns)")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--end", type=float, default=0)
    ap.add_argument("--preset", default="standard", choices=["light", "standard", "dense"])
    ap.add_argument("--size", type=int, default=1600)
    ap.add_argument("--lenses", default="both", choices=["both", "front", "back"],
                    help="Use both lenses or only one (front = lens 0, middle of the preview)")
    ap.add_argument("--colour", default="auto", choices=["auto", "dji", "normal", "dlog", "custom"],
                    help="Colour profile: auto = as the recording says (Osmo 360; default), dji = D-Log M converted "
                         "with DJI's LUT, normal = filmed with normal colours, dlog = keep D-Log M flat, "
                         "custom = own LUT (--lut)")
    ap.add_argument("--lut", default="", help="Own .cube LUT (implies --colour custom)")
    ap.add_argument("--mask", default="", help="Equirectangular mask PNG (white = keep)")
    ap.add_argument("--mask-colmap", default="",
                    help="Equirectangular mask PNG for COLMAP only (white = keep): sky, water, trees in the wind; "
                         "the trainers still see these areas")
    ap.add_argument("--colmap-margin", type=float, default=None,
                    help="Grow the mask by this many degrees for COLMAP only (default 3; 0 = same mask)")
    ap.add_argument("--mask-bottom", type=float, default=0, help="Ignore everything more than N degrees below the horizon")
    ap.add_argument("--mapper", default="global", choices=["global", "incremental"])
    ap.add_argument("--matcher", default="sequential", choices=["sequential", "loop", "exhaustive"],
                    help="sequential = video pairs (fast), loop = video pairs plus a search for places seen again "
                         "(downloads COLMAP's 72 MB vocabulary tree once), exhaustive = every pair (slow)")
    ap.add_argument("--stages", default="extract,colmap")
    ap.add_argument("--trainer", default="brush", choices=["brush", "lichtfeld"])
    ap.add_argument("--steps", type=int, default=30000)
    ap.add_argument("--no-exposure", action="store_true", help="Do not even out exposure and white balance over time")
    ap.add_argument("--no-lens-match", action="store_true", help="Do not match the back lens to the front lens")
    ap.add_argument("--append", action="store_true",
                    help="Add this recording's frames to those already in the project (several recordings, one model)")
    ap.add_argument("--no-pose-check", action="store_true",
                    help="Keep the COLMAP model as it is; do not place again or remove frames off the camera path")
    a = ap.parse_args(argv)

    mask = None
    if a.mask:
        mask = imread(a.mask, cv2.IMREAD_GRAYSCALE)
    elif a.mask_bottom:
        mask = bottom_mask(a.mask_bottom)
    extra = imread(a.mask_colmap, cv2.IMREAD_GRAYSCALE) if a.mask_colmap else None
    colour = a.colour
    if colour == "auto" and not a.lut:
        # the Osmo 360 stores its colour profile; anything else keeps the earlier default (DJI LUT)
        from .osv import probe
        try:
            prof = probe(a.osv).colour_profile
        except ValueError:
            prof = ""
        colour = {"dlog": "dji", "normal": "normal"}.get(prof, "dji")
        print(f"Colour: {colour}" + (f" (the recording says {'D-Log M' if prof == 'dlog' else 'normal colours'})" if prof else ""))
    opts = {"fps": a.fps, "start": a.start, "end": a.end or None, "preset": a.preset, "size": a.size, "lenses": a.lenses, "frame_source": a.frame_source,
            "lut": a.lut, "colour": "custom" if a.lut else colour, "mapper": a.mapper, "matcher": a.matcher, "stages": a.stages.split(","),
            "trainer": a.trainer, "steps": a.steps,
            "match_exposure": not a.no_exposure, "match_lenses": not a.no_lens_match,
            "pose_check": not a.no_pose_check, "append": a.append,
            **({"align_margin": a.colmap_margin} if a.colmap_margin is not None else {})}
    job = start_job(a.osv, a.project, opts, mask, None, extra)
    last = ""
    while job.thread.is_alive():
        time.sleep(1)
        st = job.snapshot(10**9)
        cur = next((s for s in st["stages"] if s["status"] == "running"), None)
        line = f"{cur['label']}: {cur['progress'] * 100:5.1f}%  {cur['message']}" if cur else ""
        if line != last:
            print(line, flush=True)
            last = line
    st = job.snapshot(10**9)
    if st["status"] != "done":
        print("ERROR:", st["error"], file=sys.stderr)
        return 1
    # the pose check report is for the app to draw; colmap/posecheck.json has it
    result = {k: ({kk: vv for kk, vv in v.items() if kk != "report"} if isinstance(v, dict) else v)
              for k, v in st["result"].items()}
    print("Done:", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
