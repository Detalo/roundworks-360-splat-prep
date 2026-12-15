"""Video -> sharp frames -> pinhole views + masks, written into the project folder.

- ffmpeg decodes both lenses side by side (hstack) and pipes raw BGR frames
- keyframe mode: only the keyframes are decoded (fast); a keyframe clearly blurred against its
  neighbours is swapped for the sharpest frame decoded just around it
- every-frame mode: sharpest of N candidates per output frame
- sharpness: Laplacian variance on a half-size copy, inside the mask (class Sharpness)
- each frame: brightness tables, then one remap per view, written by a thread pool
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import geometry as g, timing
from .tools import imwrite, tool_path


MIN_FRAMES = 3  # COLMAP's global mapper discards models with fewer registered frames


class Cancelled(Exception):
    pass


def _ff_escape(path: str) -> str:
    """- path quoted for an ffmpeg filter argument"""
    p = str(Path(path).resolve()).replace("\\", "/")
    return p.replace(":", "\\:").replace("'", "\\'")


def _levels(offset):
    """- colorlevels input/output points that add offset to every value; all within 0..1, because a
      negative input black point means "find it in the frame" to colorlevels"""
    return (0.0, 1 - offset, offset, 1.0) if offset >= 0 else (-offset, 1.0, 0.0, 1 + offset)


def _level_pairs(offset):
    """- offset: (r, g, b)"""
    return [(f"{c}{k}", f"{v:.6f}") for c, o in zip("rgb", offset) for k, v in zip(("imin", "imax", "omin", "omax"), _levels(o))]


def level_commands(lens, graph_times, offsets):
    """- sendcmd lines for one lens: each frame's (r, g, b) offset, from halfway after the frame before
      (the first frame's offset is set on the filter itself; unchanged offsets are left out)"""
    out, last = [], offsets[0] if offsets else (0.0,) * 3
    for i in range(1, len(offsets)):
        if max(abs(a - b) for a, b in zip(offsets[i], last)) < 5e-4:
            continue
        at = (graph_times[i - 1] + graph_times[i]) / 2
        out.append(f"{at:.4f} " + ", ".join(f"colorlevels@l{lens} {k} {v}" for k, v in _level_pairs(offsets[i])) + ";")
        last = offsets[i]
    return out


def ffmpeg_cmd(info, start, end, rate, lut=None, decoder="cpu", scale=None, frames=None, keyframes=False, levels=None):
    """- ffmpeg command that pipes raw BGR frames: both lenses side by side, or the plain video
    - decoder: key of gpu.DECODERS; scale: output size (previews); keyframes: decode only those
    - levels: per lens ((r, g, b) offset, sendcmd file or None): added to the code values before the LUT"""
    from .gpu import DECODERS, lens_chain
    fps = f"fps={rate:.6f}," if rate else ""
    if info.kind == "video":
        chain = lens_chain(decoder, info.lenses[0].stream, fps, info.bit_depth)
        if scale:
            chain += f",scale={scale[0]}:{scale[1]}"
    else:
        l0, l1 = info.lenses
        # scaled grabs (previews): scale each lens first, so hstack and the LUT work on the small image
        # (thumbs of 132 s 8K with DJI's LUT: 37 s -> 6.5 s; differences of a few levels, previews only)
        per_lens = f",scale={scale[0] // 2}:{scale[1]}" if scale else ""
        lv = ["", ""]
        for i, (offset, cmds) in enumerate(levels or []):
            lv[i] = (",format=gbrp16le" + (f",sendcmd=f='{_ff_escape(cmds)}'" if cmds else "")
                     + f",colorlevels@l{i}=" + ":".join(f"{k}={v}" for k, v in _level_pairs(offset)))
        chain = (f"{lens_chain(decoder, l0.stream, fps, info.bit_depth)}{lv[0]}{per_lens}[a];"
                 f"{lens_chain(decoder, l1.stream, fps, info.bit_depth)}{lv[1]}{per_lens}[b];"
                 "[a][b]hstack=inputs=2")
    if not scale:
        # full-size frames: 16-bit RGB until the end. Otherwise format=bgr24 makes ffmpeg turn the
        # 10-bit video into 8 bit right after decoding, and the LUT works on rounded log values
        # (D-Log M + DJI LUT on 8K: off by 1.0 level on average and up to 60; 16-bit: at most 1)
        chain += ",format=gbrp16le"
    if lut:
        chain += f",lut3d=file='{_ff_escape(lut)}'"
    chain += ",format=bgr24"
    cmd = [tool_path("ffmpeg"), "-v", "error", "-nostdin"]
    if keyframes:
        # decode only the keyframes: every other frame depends on its predecessors, so skipping
        # them avoids decoding the whole video (about 10x faster on the Osmo 360's 1 s GOP)
        cmd += ["-skip_frame", "nokey"]
    cmd += DECODERS.get(decoder, DECODERS["cpu"])[0]
    if frames == 1:
        cmd += ["-threads", "1"]  # frame threading only delays a single frame (~0.3 s per preview)
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", info.path]
    if end:
        cmd += ["-t", f"{max(0.01, end - (start or 0)):.3f}"]
    cmd += ["-filter_complex", chain, "-an", "-sn", "-dn"]
    if keyframes:
        cmd += ["-fps_mode", "passthrough"]  # otherwise ffmpeg repeats frames to fill the gaps
    if frames:
        cmd += ["-frames:v", str(frames)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    return cmd


def frame_size(info, scale=None):
    """- (w, h) of the frames ffmpeg_cmd pipes"""
    if scale:
        return scale
    L = info.lenses[0]
    return (L.width, L.height) if info.kind == "video" else (L.width * 2, L.height)


def grab_frame(info, t, lut=None, scale=None, levels=None, keyframe=False):
    """- one BGR frame at time t; falls back to the CPU decoder; levels: as in ffmpeg_cmd
    - keyframe: the first keyframe from t on instead, decoding only that (9 grabs of 8K: 10 s -> 4 s)"""
    from .gpu import pick_decoder
    w, h = frame_size(info, scale)
    best = pick_decoder(info)
    for dec in dict.fromkeys([best, "cpu"]):
        cmd = ffmpeg_cmd(info, t, None, None, lut, decoder=dec, scale=scale, frames=1, levels=levels, keyframes=keyframe)
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0 and len(res.stdout) >= w * h * 3:
            return np.frombuffer(res.stdout[: w * h * 3], np.uint8).reshape(h, w, 3).copy()
    raise RuntimeError("ffmpeg could not read a frame: " + res.stderr.decode(errors="ignore")[-400:])


TURN_STEP_360 = 30.0    # a 360° camera: every view still overlaps its neighbour frame's
TURN_STEP_VIDEO = 15.0  # an ordinary camera sees far less, so it needs a frame sooner
MOTION_DECODE_FPS = 10  # frames decoded per second to pick the sharpest near each wanted moment
KF_REPLACE_BELOW = 0.7  # a keyframe less sharp than this share of the keyframes around it gets a closer look
KF_MIN_GAIN = 1.15      # ... and is replaced only by a frame at least this much sharper
KF_WINDOW = 0.25        # seconds on either side of it that are searched
KF_WINDOW_FPS = 30      # frames per second decoded there
# a keyframe the camera's turning blurs by more than this (pixels in the views, from the motion data
# and the shutter) is swapped for the calmest frame within KF_WINDOW s, if that one blurs a third less;
# the motion data orders frames by sharpness well once the blur differs by a pixel or more
# (Spearman -0.77), below that compression decides (-0.05)
KF_TURN_BLUR = 1.5
TURN_WINDOW = 0.15      # a frame added in a turn: the sharpest within this many seconds of the moment


def movement(info):
    """- the camera's recorded orientation, if it can drive the frame choice (else None)
    - Auto needs the accelerometer too, to tell walking from standing"""
    from .motion import read_attitudes
    found = read_attitudes(info.path, info.fps)
    return found[0] if found else None


def frame_plan(info, opts):
    """- how frames are taken: keyframes (times, step), every frame, or by movement, plus the count
    - auto: keyframes while the wanted rate is at most the keyframe rate (~10x faster), without the
      ones taken while standing still when the recording has the camera's motion data
    - motion: chosen by movement from every frame (slower; for very fast turns)"""
    from .osv import keyframe_interval
    start = min(max(0.0, float(opts.get("start") or 0)), info.duration)
    end = min(max(start, float(opts.get("end") or info.duration)), info.duration)
    fps = float(opts.get("fps") or 1)
    source = opts.get("frame_source") or "auto"
    att = movement(info) if source in ("auto", "motion") else None
    if source == "motion":
        if att is not None:
            from .motion import movement_plan
            turn = TURN_STEP_360 if info.kind == "osv" else TURN_STEP_VIDEO
            times = movement_plan(att, start, end, 1 / fps, turn, max(0.2, 0.5 / fps))
            return {"mode": "motion", "times": times, "step": None, "count": len(times),
                    "decoded": int((end - start) * min(info.fps, MOTION_DECODE_FPS)),
                    "source": int((end - start) * info.fps),
                    "rate": round(len(times) / max(end - start, 1e-6), 3), "turn": turn,
                    "walking": att.accel is not None}
    kfi = keyframe_interval(info)
    # relative tolerance: 23.976 fps footage has keyframes every 2.002 s, so 0.5 fps must still count
    use_kf = kfi is not None and (source == "keyframes" or (source == "auto" and fps <= 1.01 / kfi))
    if use_kf:
        step = max(1, round((1 / kfi) / fps))
        times = [t for t in info.keyframes if start - 1e-6 <= t < end][::step]
        still, still_times, turns = 0, [], []
        turn = TURN_STEP_360 if info.kind == "osv" else TURN_STEP_VIDEO
        if source == "auto" and att is not None and att.accel is not None:
            from .motion import drop_still
            kept = drop_still(att, times, turn)
            keep = set(kept)
            still, still_times, times = len(times) - len(kept), [t for t in times if t not in keep], kept
        if source == "auto" and att is not None:
            # where the camera turned too far between two keyframes, a frame is added in between,
            # decoded just there, so every view still overlaps the frame before
            from .motion import turn_fill
            turns = turn_fill(att, times, turn)
        return {"mode": "keyframes", "times": sorted(times + turns), "turn_times": turns, "step": step,
                "count": len(times) + len(turns), "still_times": still_times,
                "decoded": sum(1 for t in info.keyframes if start - 1e-6 <= t < end),
                # each added frame: decoded from the keyframe before it, about half a keyframe gap
                "extra_source": int(len(turns) * info.fps * (kfi * step / 2 + 2 * TURN_WINDOW)),
                "rate": round(1 / (kfi * step), 3), "still": still, "turns": len(turns), "turn": turn}
    cand = max(1, int(opts.get("candidates") or 3))
    return {"mode": "every", "times": None, "step": None, "count": int(max(0.0, end - start) * fps), "rate": fps,
            "decoded": int(max(0.0, end - start) * min(info.fps, fps * cand)),
            # ffmpeg decodes every frame of the range to hand over a few, so that sets the time
            "source": int(max(0.0, end - start) * info.fps)}


@functools.lru_cache(maxsize=4)
def _centre_disc(h):
    """- central part of a fisheye circle of size h (its rim is always soft)"""
    yy, xx = np.mgrid[:h, :h]
    return ((xx - h / 2) ** 2 + (yy - h / 2) ** 2) < (0.38 * h) ** 2


SHARP_SCALE = 2  # measured on a half-size copy: at 1/8 a 4 px motion blur still scored 91 % of sharp, at 1/2 36 %


def lens_mask(lens, li, eq_mask, size):
    """- which pixels of one fisheye lens, scaled to size x size, the painted mask keeps
    - inverts the lens model: pixel -> angle from the axis -> direction -> equirect mask"""
    s = size / lens.height
    ts = np.linspace(0, np.radians(120), 6000)
    r = g.lens_radius(ts, lens.k)
    grow = int(np.argmax(np.diff(r) <= 0)) or len(r) - 1   # the radius grows up to here
    yy, xx = np.mgrid[:size, :size].astype(np.float32) + 0.5
    x, y = (xx - lens.cx * s) / (lens.fx * s), (yy - lens.cy * s) / (lens.fy * s)
    th = np.interp(np.hypot(x, y), r[:grow], ts[:grow])
    ph = np.arctan2(y, x)
    d_lens = np.stack([np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph), np.cos(th)], -1)
    H, W = eq_mask.shape[:2]
    u, v = g.dirs_to_equirect(d_lens @ g.R_LENS_FROM_RIG[li], W, H)   # d_lens = d_rig @ R.T, so d_rig = d_lens @ R
    return cv2.remap(eq_mask, u, v, cv2.INTER_NEAREST, borderMode=cv2.BORDER_WRAP) > 127


class Sharpness:
    """Sharpness score for choosing between frames of one recording.
    - variance of the Laplacian on a half-size grey copy
    - fisheyes: only the centre of each used lens (the rim is always soft) and only where the mask
      keeps: you and the pole move with the camera, so they stay sharp and would hide the blur
    - comparable between frames of one run only"""

    def __init__(self, info, eq_mask=None, lenses=(0, 1)):
        self.video = info.kind == "video"
        self.lenses = (0,) if self.video else tuple(lenses)
        w, h = frame_size(info)
        self.size = (w // SHARP_SCALE, h // SHARP_SCALE)
        hh = self.size[1]
        if self.video:
            m = np.ones((hh, self.size[0]), bool)
            if eq_mask is not None:
                x0, y0, bw, bh = g.fit_box(w, h, eq_mask.shape[1], eq_mask.shape[0])
                m = cv2.resize(eq_mask[y0:y0 + bh, x0:x0 + bw], self.size, interpolation=cv2.INTER_NEAREST) > 127
            self.masks = [m if m.mean() > 0.05 else np.ones_like(m)]
            return
        disc = _centre_disc(hh)
        self.masks = []
        for li in self.lenses:
            m = disc
            if eq_mask is not None:
                mk = disc & lens_mask(info.lenses[li], li, eq_mask, hh)
                m = mk if mk.mean() > 0.05 else disc   # almost all masked: the centre is better than nothing
            self.masks.append(m)

    def __call__(self, frame):
        small = cv2.resize(frame, self.size, interpolation=cv2.INTER_AREA)
        lap = cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_32F)
        if self.video:
            return float(lap[self.masks[0]].var())
        hh = self.size[1]
        return float(sum(lap[:, li * hh:(li + 1) * hh][m].var() for li, m in zip(self.lenses, self.masks)))


_maps_cache = {"key": None, "maps": None}


class PlainView:
    """The one "view" of an ordinary video.
    - frame scaled so its long side is at most `size`
    - mask cut out of the letterboxed preview
    - same interface as geometry.ViewMaps
    """

    def __init__(self, info, size, eq_mask=None, eq_align=None, margin_deg=0.0):
        w, h = info.lenses[0].width, info.lenses[0].height
        s = min(1.0, size / max(w, h))
        self.out = (max(2, int(round(w * s))), max(2, int(round(h * s))))
        # yaw/pitch/fov are only stored in views.json; COLMAP solves the real intrinsics
        self.view = g.View("cam", 0, 0.0, 0.0, 60.0, max(self.out))

        def cut(eq):
            x0, y0, bw, bh = g.fit_box(w, h, eq.shape[1], eq.shape[0])
            return cv2.resize(eq[y0:y0 + bh, x0:x0 + bw], self.out, interpolation=cv2.INTER_NEAREST), bw

        mask = np.full(self.out[::-1], 255, np.uint8)
        if eq_mask is not None:
            mask = cv2.erode(cut(eq_mask)[0], np.ones((5, 5), np.uint8))
        self.mask = mask
        self.keep_fraction = float((mask > 0).mean())
        # COLMAP's mask; a plain video's field of view is unknown, so the margin is as wide as it
        # looks in the preview, where 360° span its full width
        src = eq_align if eq_align is not None else eq_mask
        if src is None or (eq_align is None and margin_deg <= 0):
            self.align_mask = mask
        else:
            a, bw = cut(src)
            r = int(round(margin_deg / 360 * src.shape[1] * self.out[0] / bw)) if margin_deg > 0 else 0
            self.align_mask = cv2.erode(g.grow_masked(a, r), np.ones((5, 5), np.uint8))
        self.align_keep_fraction = float((self.align_mask > 0).mean())

    def render(self, frame_bgr, table=None):
        img = frame_bgr if frame_bgr.shape[1::-1] == self.out else cv2.resize(frame_bgr, self.out, interpolation=cv2.INTER_AREA)
        if table is not None:
            img = cv2.LUT(img, table)
        img = img.copy() if img is frame_bgr else img
        img[self.mask == 0] = 0
        return img


# COLMAP's mask is the painted one grown by this many degrees: a mask that misses you by a little
# still keeps COLMAP off you, and the trainers lose nothing around it
ALIGN_MARGIN = 3.0


def align_margin(opts):
    """- the margin in degrees a run uses (the default when the options leave it out)"""
    v = opts.get("align_margin")
    return ALIGN_MARGIN if v is None else max(0.0, float(v))


def align_mask(eq_mask, eq_extra):
    """- equirect mask for COLMAP before the margin: the training mask plus what is masked for COLMAP only"""
    if eq_mask is not None and eq_extra is not None and eq_extra.shape[:2] != eq_mask.shape[:2]:
        eq_extra = cv2.resize(eq_extra, eq_mask.shape[1::-1], interpolation=cv2.INTER_NEAREST)
    return g.combine_masks(eq_mask, eq_extra)


def plan_views(info, opts, eq_mask, eq_extra=None):
    """- (views to write, names of views dropped because they are mostly masked)
    - a view is dropped by the training mask; the COLMAP-only mask never drops one"""
    margin = align_margin(opts)
    eq_align = align_mask(eq_mask, eq_extra) if eq_extra is not None else None
    if info.kind == "video":
        v = PlainView(info, int(opts["size"]), eq_mask, eq_align, margin)
        return ([v], []) if v.keep_fraction >= opts.get("min_keep", 0.3) else ([], ["cam"])
    views = g.make_views(opts["preset"], int(opts["size"]), g.lens_indices(opts.get("lenses")))
    circle = opts.get("circle", g.DEFAULT_CIRCLE)
    # Re-running with the same views, lenses and mask reuses the remap tables (seconds saved
    # per run in the app). Only the last set is kept: 10 views at 1600 px are ~150 MB.
    key = (tuple((v.name, v.yaw, v.pitch, v.fov, v.size) for v in views), circle,
           tuple((L.fx, L.fy, L.cx, L.cy, tuple(L.k), L.width) for L in info.lenses),
           hashlib.sha1(eq_mask.tobytes()).hexdigest() if eq_mask is not None else None,
           hashlib.sha1(eq_align.tobytes()).hexdigest() if eq_align is not None else None, margin)
    if _maps_cache["key"] == key:
        maps = _maps_cache["maps"]
    else:
        maps = []
        for v in views:
            lens = info.lenses[v.lens]
            maps.append(g.ViewMaps(v, lens, g.theta_max(lens, circle), eq_mask, eq_align, margin))
        _maps_cache.update(key=key, maps=maps)
    keep = [m for m in maps if m.keep_fraction >= opts.get("min_keep", 0.3)]
    dropped = [m.view.name for m in maps if m.keep_fraction < opts.get("min_keep", 0.3)]
    return keep, dropped


def extract(info, project: Path, opts: dict, eq_mask, progress, log, cancel: threading.Event, eq_extra=None):
    """- extract the frames of one run into the project folder (layout below)
    - writes colmap/views.json and colmap/image_list.txt for the COLMAP stage"""
    t_start = time.perf_counter()
    timing.begin_step("frames")
    start = min(max(0.0, float(opts.get("start") or 0)), info.duration)
    end = min(max(start, float(opts.get("end") or info.duration)), info.duration)
    out_fps = float(opts["fps"])
    fplan = frame_plan(info, opts)
    kf_mode = fplan["mode"] == "keyframes"
    motion_mode = fplan["mode"] == "motion"
    if motion_mode:
        targets = fplan["times"]
        rate = min(info.fps, MOTION_DECODE_FPS)
        cand = 1
        window = min(0.2, 0.4 * max(0.2, 0.5 / out_fps))   # sharpest within this many seconds of each moment
        expected = len(targets)
        log(f"Frames: by movement, {expected} frames: one per {1 / out_fps:g} s of walking, one per "
            f"{fplan['turn']:g}° of turning" + (", none while standing" if fplan["walking"] else "")
            + f"; the sharpest within ±{window:.2f} s of each.")
    elif kf_mode:
        kf_times = [t for t in info.keyframes if start - 1e-6 <= t < end]
        wanted = set(fplan["times"])
        kf_keep = {i for i, t in enumerate(kf_times) if t in wanted}
        # every frame's place in recording order; the frames added in turns fill their places afterwards
        slot = {t: i + 1 for i, t in enumerate(fplan["times"])}
        cand, rate = 1, None
        expected = fplan["count"]
        log(f"Frames: keyframes only, {fplan['rate']:g} per second (fast; blurred ones are replaced afterwards)."
            + (f" Left out {fplan['still']} taken while standing still (from the camera's motion data)."
               if fplan.get("still") else "")
            + (f" Adding {fplan['turns']} between keyframes where the camera turned more than {fplan['turn']:g}°."
               if fplan.get("turns") else ""))
    else:
        cand = max(1, int(opts.get("candidates", 3)))
        rate = min(info.fps, out_fps * cand)
        cand = max(1, int(round(rate / out_fps)))
        expected = int((end - start) * out_fps)
        log(f"Frames: every frame decoded, sharpest of {cand} per output frame.")
    if expected < MIN_FRAMES:
        raise RuntimeError(f"Only {expected} frame(s) in this time range. COLMAP needs at least {MIN_FRAMES}, "
                           f"better 10 or more: choose a longer range or more frames per second.")
    quality = int(opts.get("jpeg_quality", 95))

    maps, dropped = plan_views(info, opts, eq_mask, eq_extra)
    margin = align_margin(opts)
    # what COLMAP, the sharpness score and the lens matching look at: the training mask, what is
    # masked for COLMAP only, and the margin (here roughly; each view gets it exactly)
    eq_look = g.grow_masked_eq(align_mask(eq_mask, eq_extra), margin)
    if not maps:
        raise RuntimeError("Every view is almost fully masked. Make the mask smaller.")
    log(f"{len(maps)} views per frame: {', '.join(m.view.name for m in maps)}")
    if dropped:
        log(f"Skipped because mostly masked: {', '.join(dropped)}")
    if any(m.align_mask is not m.mask for m in maps):
        tm = np.mean([m.keep_fraction for m in maps])
        am = np.mean([m.align_keep_fraction for m in maps])
        why = ([f"the mask grown by {margin:g}°"] if margin > 0 else []) + (
            ["what is masked for COLMAP only"] if eq_extra is not None and (eq_extra < 128).any() else [])
        log(f"Masks: the trainers see {tm * 100:.0f} % of the views, COLMAP {am * 100:.0f} % "
            f"({' plus '.join(why)}).")

    # Layout (names are unique across views, e.g. L0_C/L0_C_f00001.jpg):
    #   images/<view>/<view>_fNNNNN.jpg          the images
    #   images/masks/<view>_fNNNNN.png           masks where Brush looks (next to the view folders)
    #   masks/<view>/<view>_fNNNNN.png           same masks in the usual COLMAP-dataset place
    #   colmap/masks/<view>/<view>_fNNNNN.jpg.png  masks for COLMAP's feature extraction: wider (margin,
    #                                              areas masked for COLMAP only), the images are not blacked there
    #   colmap/image_list.txt                    keeps COLMAP away from images/masks
    img_dir = project / "images"
    msk_dir = project / "masks"
    cmsk_dir = project / "colmap" / "masks"
    brush_dir = img_dir / "masks"
    # add to the frames already there (another recording of the same place), or start over
    prev = None
    vj = project / "colmap" / "views.json"
    if opts.get("append") and vj.exists():
        prev = json.loads(vj.read_text())
        sig = lambda vs: [(v["name"], v["lens"], v["yaw"], v["pitch"], v["fov"], v["size"]) for v in vs]  # noqa: E731
        mine = [{"name": m.view.name, "lens": m.view.lens, "yaw": m.view.yaw, "pitch": m.view.pitch,
                 "fov": m.view.fov, "size": m.view.size} for m in maps]
        if prev.get("kind") != info.kind or sig(prev.get("views", [])) != sig(mine):
            raise RuntimeError("The frames already in this project were made with other views (lenses, view layout, "
                               "image size or mask). Use the same settings to add this recording, or choose a new "
                               "project folder.")
        log(f"Adding to the {prev.get('count', 0)} frames already in the project.")
    else:
        # remove the output of an earlier extraction so old frames and views don't linger
        for d in (img_dir, msk_dir, cmsk_dir, project / "images_removed"):
            if d.exists():
                shutil.rmtree(d)
        for f in ("features.db", "features.json"):
            (project / "colmap" / f).unlink(missing_ok=True)
    offset = max([f["index"] for f in (prev or {}).get("frames", [])], default=0)
    sources = (prev or {}).get("sources") or ([{"path": (prev or {}).get("source", "")}] if prev else [])
    src_i = len(sources)
    sources = sources + [{"path": info.path, "start": round(start, 3), "end": round(end, 3)}]
    brush_dir.mkdir(parents=True, exist_ok=True)
    for m in maps:
        for d in (img_dir, msk_dir, cmsk_dir):
            (d / m.view.name).mkdir(parents=True, exist_ok=True)
    mask_png = {m.view.name: cv2.imencode(".png", m.mask)[1].tobytes() for m in maps}
    align_png = {m.view.name: (mask_png[m.view.name] if m.align_mask is m.mask else
                               cv2.imencode(".png", m.align_mask)[1].tobytes()) for m in maps}

    # brightness: even out exposure and white balance over time, match back lens to front lens
    from .osv import read_exposure, read_white_balance
    from .tone import ExposureLeveler, LensMatcher, WhiteBalanceLeveler, make_table
    from .luts import resolve as resolve_colour
    lut_path, curve = resolve_colour(opts, log)
    lut_applied = curve == "gamma"  # finished Rec.709-like colours (LUT applied or normal profile)
    colour = opts.get("colour") or ("custom" if opts.get("lut") else "dlog")
    if colour == "dji" and not lut_path:
        log("Colour: D-Log M kept flat, because DJI's LUT is not available.")
    else:
        log({"dji": "Colour: D-Log M converted with DJI's Osmo 360 LUT.",
             "normal": "Colour: normal profile, no conversion.",
             "custom": f"Colour: own LUT {Path(lut_path).name if lut_path else '(none chosen)'}.",
             "dlog": "Colour: D-Log M kept flat."}.get(colour, ""))
    leveler = wb = None
    if opts.get("match_exposure", True):
        expo = read_exposure(info)
        if expo is None:
            log("Exposure correction off: no ISO/shutter data found in this file.")
        else:
            leveler = ExposureLeveler(expo, info.fps, start, end, float(opts.get("max_stops", 2.0)))
            lo, hi = leveler.spread(start, end)
            log(f"Exposure varies from {lo:+.1f} to {hi:+.1f} stops around the median in this range; "
                f"evening out, at most ±{leveler.max:.1f} stops"
                + (", in D-Log M before the LUT." if lut_path and info.colour_profile != "normal" else "."))
        kelvin = read_white_balance(info)
        wb = WhiteBalanceLeveler(kelvin, info.fps, start, end) if kelvin is not None else None
        if wb is not None and (wb.kelvin is None or 1e6 / wb.kelvin[0] - 1e6 / wb.kelvin[1] < 2):   # none, or fixed
            wb = None
        if wb is not None:
            log(f"White balance varies from {wb.kelvin[0]:.0f} to {wb.kelvin[1]:.0f} K in this range; "
                "evening out its colour shift.")
    # with a LUT the exposure is evened out on the D-Log M values before it, as an offset in ffmpeg:
    # on COLMAP points seen at 0.6+ stops apart the colours then differed by 7.1 levels, after the
    # LUT (gamma 2.4) by 8.8, uncorrected by 11.0 (noise floor 4.3)
    pre_lut = ((leveler is not None or wb is not None) and lut_path is not None and info.colour_profile != "normal"
               and info.kind != "video")   # ffmpeg_cmd adds the levels to the two lenses only
    from .tone import DLOG_STOP
    tmp = []   # temp folder for the sendcmd files, made when the first one is written

    def lens_stops(t):
        """- (2, 3): correction in stops per lens and BGR channel at time t, exposure plus white balance"""
        e = leveler.stops(t) if leveler is not None else np.zeros(2)
        return e[:, None] + (wb.stops(t) if wb is not None else np.zeros(3))[None, :]

    def lens_levels(graph_times, origin):
        """- per lens (first offset, sendcmd file) for frames at these filter-graph times, or None"""
        if not pre_lut:
            return None
        out = []
        for li in range(2):
            offs = [tuple(DLOG_STOP * lens_stops(origin + t)[li, ::-1]) for t in graph_times]
            lines = level_commands(li, graph_times, offs)
            f = None
            if lines:
                if not tmp:
                    tmp.append(Path(tempfile.mkdtemp(prefix="roundworks-")))
                f = tmp[0] / f"levels{li}.txt"
                f.write_text("\n".join(lines) + "\n")
            out.append((offs[0] if offs else (0.0,) * 3, str(f) if f else None))
        return out
    video = info.kind == "video"
    lenses = (0,) if video else g.lens_indices(opts.get("lenses"))
    if video:
        log("Plain video: one camera, COLMAP will estimate its lens.")
    elif len(lenses) == 1:
        log(f"Only the {'front' if lenses[0] == 0 else 'back'} lens is used.")
    # matching the back lens to the front only matters when both end up in the images
    matcher = (LensMatcher(info, eq_look, lut_applied)
               if opts.get("match_lenses", True) and len(lenses) == 2 else None)
    if matcher is not None and not matcher.ok:
        log("Lens matching off: the mask covers the strip both lenses see.")
        matcher = None

    def lens_start():
        """- lens match for frames before the first one whose strip can be measured: the median of
          small frames spread over the range (otherwise they stay uncorrected)"""
        found = []
        for t in np.linspace(start, end, 11)[1:-1]:
            if cancel.is_set():
                raise Cancelled()
            try:
                r = matcher.measure(grab_frame(info, t, lut_path, scale=matcher.size, levels=lens_levels([0.0], t),
                                                keyframe=True))
            except RuntimeError:
                continue
            if r is not None:
                found.append(r)
        log(f"Lens matching: the first frame's overlap strip cannot be measured (something close to the camera, "
            f"or too dark or bright); "
            f"{len(found)} of 9 frames across the range give the start value.")
        return np.median(found, 0) if found else None

    if matcher is not None:
        matcher.start = lens_start

    w, h = frame_size(info)
    fsize = w * h * 3
    score = Sharpness(info, eq_look, lenses)
    # remap, LUT and JPEG encoding release the GIL, so writing scales with the cores; each task
    # holds one full side-by-side frame (~88 MB), so at most 6 are in flight
    pool = ThreadPoolExecutor(max_workers=max(2, min(6, os.cpu_count() or 4)))
    pending = []
    frames_meta = []

    def write(idx, frame, tables):
        for m in maps:
            v = m.view.name
            name = f"{v}_f{idx:05d}"
            img = m.render(frame, tables[m.view.lens] if tables else None)
            # full colour resolution (4:4:4) instead of the usual half: +0.6 dB, files 12-18 % larger
            imwrite(img_dir / v / f"{name}.jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality,
                    cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
            # training masks where the trainers look; COLMAP's own, wider one apart
            for path, png in ((msk_dir / v / f"{name}.png", mask_png[v]), (brush_dir / f"{name}.png", mask_png[v]),
                              (cmsk_dir / v / f"{name}.jpg.png", align_png[v])):
                with open(path, "wb") as f:
                    f.write(png)

    def read_frame(proc, buf):
        """- next raw frame from ffmpeg into buf; False at the end"""
        view, got = memoryview(buf), 0
        while got < fsize:
            k = proc.stdout.readinto(view[got:got + (4 << 20)])
            if not k:
                return False
            got += k
        return True

    # times frames carry in the filter graph: seconds after the seek point, or n / rate after the fps filter
    graph_times = ([t - start for t in kf_times] if kf_mode else
                   [n / rate for n in range(int((end - start) * rate) + 2)])
    main_levels = lens_levels(graph_times, start)

    def run(decoder):
        cmd = ffmpeg_cmd(info, start, end, rate, lut_path, decoder=decoder, keyframes=kf_mode, levels=main_levels)
        log("ffmpeg " + " ".join(cmd[1:]))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        n = 0
        best = None
        out_idx = 0
        j = [0]   # moment being filled (motion mode)
        buf = bytearray(fsize)
        try:
            while True:
                if cancel.is_set():
                    raise Cancelled()
                if not read_frame(proc, buf):
                    break
                frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3).copy()
                if motion_mode:
                    t = start + n / rate
                    n += 1
                    # frames past the current moment's window: hand over its sharpest, move on
                    while j[0] < len(targets) and t > targets[j[0]] + window:
                        if best is not None:
                            out_idx += 1
                            _flush(out_idx, best)
                            best = None
                            progress(min(0.999, out_idx / max(1, expected)), f"Frame {out_idx} of {expected}")
                        j[0] += 1
                    if j[0] >= len(targets):
                        break
                    if t >= targets[j[0]] - window:
                        s = score(frame)
                        if best is None or s > best[0]:
                            best = (s, frame, t)
                    continue
                if kf_mode:
                    t = kf_times[n] if n < len(kf_times) else (kf_times[-1] if kf_times else start) + (n - len(kf_times) + 1)
                    n += 1
                    if (n - 1) not in kf_keep:
                        continue
                    s = score(frame)   # scored to find blurred keyframes afterwards
                    out_idx += 1
                    _flush(slot.get(t, out_idx), (s, frame, t))
                    progress(min(0.999, out_idx / max(1, expected)), f"Frame {out_idx} of ~{expected}")
                    continue
                t = start + n / rate
                s = score(frame)
                if best is None or s > best[0]:
                    best = (s, frame, t)
                n += 1
                if n % cand == 0:
                    out_idx += 1
                    _flush(out_idx, best)
                    best = None
                    progress(min(0.999, out_idx / max(1, expected)), f"Frame {out_idx} of ~{expected}")
            if best is not None:
                out_idx += 1
                _flush(out_idx, best)
        finally:
            if proc.poll() is None:
                proc.kill()
            err = proc.stderr.read().decode(errors="ignore")
            proc.wait()
        if out_idx == 0:
            raise RuntimeError("ffmpeg returned no frames. " + err[-400:])
        decoded[0] = n
        return out_idx

    def _flush(idx, best):
        idx += offset
        s, frame, t = best
        fm = {"index": idx, "time": round(t, 3), "sharpness": round(s, 1), "source": src_i}
        tables = brightness(fm, t, matcher.update(frame) if matcher is not None else None)
        frames_meta.append(fm)
        # bound memory: at most 6 frames queued
        while len([p for p in pending if not p.done()]) >= 6:
            pending[0].result()
            pending.pop(0)
        pending.append(pool.submit(write, idx, frame, tables))

    def brightness(fm, t, ratio):
        """- brightness tables for a frame at time t, noted in its frame entry"""
        if leveler is None and wb is None and matcher is None:
            return None
        stops = lens_stops(t)
        ratio = np.ones(3) if ratio is None else np.asarray(ratio, float)
        fm.update(stops=[round(float(x), 3) for x in stops[:, 1]], lens_ratio_bgr=[round(float(x), 4) for x in ratio])
        if wb is not None:
            fm["wb_stops_bgr"] = [round(float(x), 3) for x in wb.stops(t)]
        if pre_lut:   # ffmpeg already evened out exposure and white balance
            if matcher is None:
                return None
            stops = np.zeros((2, 3))
        g0 = 2.0 ** stops[0]
        g1 = 2.0 ** stops[1] / ratio  # BGR
        return [make_table(g0, lut_applied), make_table(g1, lut_applied)]

    def window_best(decoder, t0, t1, rate, frames=None):
        """- (score, frame, time) of the sharpest frame between t0 and t1, every frame at up to rate
        - t1 and rate None, frames 1: just the frame at t0"""
        # a fraction of a second: one exposure for the whole window
        lv = lens_levels([0.0], t0 if t1 is None else (t0 + t1) / 2)
        cmd = ffmpeg_cmd(info, t0, t1, rate, lut_path, decoder=decoder, frames=frames, levels=lv)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        best, n, buf = None, 0, bytearray(fsize)
        try:
            while read_frame(proc, buf):
                if cancel.is_set():
                    raise Cancelled()
                frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                s = score(frame)
                if best is None or s > best[0]:
                    best = (s, frame.copy(), t0 + n / (rate or info.fps))
                n += 1
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        decoded[0] += n
        return best

    def turn_blurred(times, skip):
        """- {keyframe position: (time, blur) of the calmest frame near it} for the keyframes the camera's
          turning blurs by more than KF_TURN_BLUR (motion data x shutter); empty without that data
        - notes each keyframe's predicted blur in frames_meta as blur_px"""
        from .motion import turn_blur
        from .osv import read_shutter
        att = None if video else movement(info)
        shutter = None if att is None else read_shutter(info)
        if shutter is None:
            return {}
        focal = max(m.view.focal for m in maps)
        hw = int(KF_WINDOW * info.fps)
        out = {}
        for i, t in enumerate(times):
            cand = np.array([t + d / info.fps for d in range(-hw, hw + 1) if start <= t + d / info.fps < end])
            sh = shutter[np.clip(np.round(cand * info.fps).astype(int), 0, len(shutter) - 1)]
            b = turn_blur(att, cand, sh, focal, info.fps)
            kb = b[np.argmin(np.abs(cand - t))]
            if not np.isfinite(kb):
                continue
            frames_meta[i]["blur_px"] = round(float(kb), 2)
            j = int(np.nanargmin(b))
            if i not in skip and kb > KF_TURN_BLUR and b[j] <= kb * 2 / 3:
                out[i] = (float(cand[j]), float(b[j]))
        return out

    def replace_blurred(decoder):
        """- keyframes clearly less sharp than the keyframes around them are swapped for the
          sharpest frame within KF_WINDOW s, decoded just there (turning, a door, a jolt)"""
        times = [f["time"] for f in frames_meta]
        sharp = [f["sharpness"] for f in frames_meta]
        from .posecheck import blurred
        flagged = sorted(blurred(list(range(len(sharp))), dict(enumerate(sharp)), KF_REPLACE_BELOW))
        turning = turn_blurred(times, set(flagged))
        if not flagged and not turning:
            return 0
        rate = min(info.fps, KF_WINDOW_FPS)

        def swap(i, got):
            s, frame, t = got
            fm = frames_meta[i]
            ratio = fm.get("lens_ratio_bgr")   # keep the smoothed lens match of the keyframe
            fm.update(time=round(t, 3), sharpness=round(s, 1), keyframe=round(times[i], 3))
            fm.pop("blur_px", None)   # was the keyframe's
            write(fm["index"], frame, brightness(fm, t, ratio))

        swapped = 0
        if turning:
            log(f"Frames: {len(turning)} keyframe(s) blurred by the camera turning (over {KF_TURN_BLUR:g} px); "
                f"trying the calmest frame within ±{KF_WINDOW:g} s of each.")
        for k, (i, (tc, bc)) in enumerate(sorted(turning.items())):
            progress(0.999, f"Calmer frame for keyframe {k + 1} of {len(turning)}")
            try:
                # seek a little before it: the first frame from there on is that one
                got = window_best(decoder, tc - 0.3 / info.fps, None, None, frames=1)
            except RuntimeError as e:
                log(f"Could not read the frame at {tc:.2f} s: {e}")
                continue
            # frames between keyframes are compressed harder, so only a clear gain is worth it
            if got is None or got[0] < sharp[i] * KF_MIN_GAIN:
                continue
            swap(i, (got[0], got[1], tc))
            frames_meta[i]["blur_px"] = round(bc, 2)
            swapped += 1
        if turning:
            log(f"Frames: replaced {swapped} of them with a calmer frame nearby." if swapped else
                "Frames: no calmer frame near them was sharper; those keyframes stay.")
        if not flagged:
            return swapped
        before = swapped
        log(f"Frames: {len(flagged)} keyframe(s) blurred compared with the ones around them; "
            f"looking for a sharper frame within ±{KF_WINDOW:g} s of each.")
        for k, i in enumerate(flagged):
            progress(0.999, f"Sharper frame for blurred keyframe {k + 1} of {len(flagged)}")
            try:
                got = window_best(decoder, max(start, times[i] - KF_WINDOW), min(end, times[i] + KF_WINDOW), rate)
            except RuntimeError as e:
                log(f"Could not look near {times[i]:.1f} s: {e}")
                continue
            # frames between keyframes are compressed harder, so only a clear gain is worth it
            if got is None or got[0] < sharp[i] * KF_MIN_GAIN:
                continue
            swap(i, got)
            swapped += 1
        log(f"Frames: replaced {swapped - before} of them with a sharper frame nearby." if swapped > before else
            "Frames: no clearly sharper frame near them; the keyframes stay.")
        return swapped

    def fill_turns(decoder):
        """- the frames planned between keyframes in fast turns: the sharpest frame near each moment"""
        turns = fplan.get("turn_times") or []
        added = 0
        for k, t in enumerate(turns):
            progress(0.999, f"Frame in a turn {k + 1} of {len(turns)}")
            try:
                got = window_best(decoder, max(start, t - TURN_WINDOW), min(end, t + TURN_WINDOW), min(info.fps, KF_WINDOW_FPS))
            except RuntimeError as e:
                log(f"Could not add a frame at {t:.1f} s: {e}")
                continue
            if got is None:
                continue
            s, frame, tt = got
            near = min(frames_meta, key=lambda f: abs(f["time"] - tt)) if frames_meta else {}
            fm = {"index": slot[t] + offset, "time": round(tt, 3), "sharpness": round(s, 1), "source": src_i, "turn": True}
            write(fm["index"], frame, brightness(fm, tt, near.get("lens_ratio_bgr")))
            frames_meta.append(fm)
            added += 1
        if turns:
            log(f"Frames: added {added} frame(s) in turns.")
        return added

    decoded = [0]
    try:
        from .gpu import decoder_label, pick_decoder
        decoder = pick_decoder(info, log)
        log(f"Video decoding: {decoder_label(decoder)}")
        try:
            count = run(decoder)
        except RuntimeError as e:
            if frames_meta or decoder == "cpu":
                raise
            log(f"{decoder_label(decoder)} failed, retrying on the CPU: {e}")
            decoder = "cpu"
            count = run(decoder)
        for p in pending:
            p.result()
        if kf_mode:
            replace_blurred(decoder)
            count += fill_turns(decoder)
            frames_meta.sort(key=lambda f: f["index"])
    finally:
        pool.shutdown(wait=True)
        for d in tmp:
            shutil.rmtree(d, ignore_errors=True)

    all_frames = ((prev or {}).get("frames", []) + frames_meta)
    meta = {
        "count": len(all_frames),
        "kind": info.kind,
        "sources": sources,
        "views": [{"name": m.view.name, "lens": m.view.lens, "yaw": m.view.yaw, "pitch": m.view.pitch,
                   "fov": m.view.fov, "size": m.view.size, "focal": m.view.focal,
                   "keep": round(m.keep_fraction, 3), "keep_colmap": round(m.align_keep_fraction, 3)} for m in maps],
        "frames": all_frames,
    }
    (project / "colmap").mkdir(exist_ok=True)
    (project / "colmap" / "views.json").write_text(json.dumps(meta, indent=1))
    (project / "colmap" / "image_list.txt").write_text("\n".join(
        f"{m.view.name}/{m.view.name}_f{f['index']:05d}.jpg" for f in all_frames for m in maps) + "\n")
    log(f"Wrote {count} frames × {len(maps)} views = {count * len(maps)} images.")
    rec = timing.current()
    if rec is not None:
        size = maps[0].view.size
        rec.add("frames", time.perf_counter() - t_start, decoded=decoded[0], source=fplan.get("source"),
                extra_source=fplan.get("extra_source"), mode=fplan["mode"],
                decoder=decoder, images=count * len(maps), in_mp=round(w * h / 1e6, 2),
                out_mp=round(size * size / 1e6, 3), size=size)
        timing.facts(input=f"{info.kind.upper()} {w}×{h} decoded, {end - start:.1f} s range, "
                           f"{count} frames × {len(maps)} views", decoder=decoder)
    corr = [f for f in frames_meta if "stops" in f]
    if corr:
        st = np.array([f["stops"][0] for f in corr])
        rr = np.array([f["lens_ratio_bgr"] for f in corr])
        if leveler is not None:
            log(f"Exposure correction applied: {st.min():+.2f} to {st.max():+.2f} stops.")
        if wb is not None:
            bs = np.array([f["wb_stops_bgr"][0] for f in corr])
            log(f"White balance correction applied: blue {bs.min():+.2f} to {bs.max():+.2f} stops, red the opposite.")
        if matcher is not None:
            med = np.median(rr, 0)
            # med is back / front; the back lens gets 1 / med
            log(f"Back lens came out {abs(med[1] - 1) * 100:.1f} % {'brighter' if med[1] > 1 else 'darker'} "
                f"than the front (median, green); "
                f"range {rr[:, 1].min():.2f}–{rr[:, 1].max():.2f}. Corrected per frame.")
    return meta
