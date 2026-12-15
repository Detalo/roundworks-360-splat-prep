"""Smoke test: every module imports, the server starts and its guards hold.

Needs only the packages in requirements.txt (no FFmpeg, COLMAP or recordings).
Run from the repository root:  python tests/smoke_test.py
"""
from __future__ import annotations

import http.client
import importlib
import json
import os
import pkgutil
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import osv2splat  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f"  ({detail})" if detail and not ok else ""), flush=True)
    if not ok:
        failures.append(name)


# 1. every module imports
for m in pkgutil.iter_modules(osv2splat.__path__):
    try:
        importlib.import_module(f"osv2splat.{m.name}")
        check(f"import osv2splat.{m.name}", True)
    except Exception as e:  # noqa: BLE001
        check(f"import osv2splat.{m.name}", False, repr(e))

# 2. version number format
check("version format", re.fullmatch(r"\d+\.\d+\.\d+(-beta\.\d+)?", osv2splat.__version__) is not None, osv2splat.__version__)

# 3. downloads are checked against their SHA-256 (offline, via a file:// URL)
import hashlib  # noqa: E402
import tempfile  # noqa: E402

from osv2splat import install  # noqa: E402

check("GitHub digest parsed", install.expected_sha256({"digest": "sha256:ABC"}) == "abc"
      and install.expected_sha256({}) is None)
with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp, "src.bin")
    src.write_bytes(b"roundworks" * 1000)
    good = hashlib.sha256(src.read_bytes()).hexdigest()
    install.download(src.as_uri(), src.stat().st_size, Path(tmp, "ok.bin"), good)
    check("download with matching checksum kept", Path(tmp, "ok.bin").read_bytes() == src.read_bytes())
    try:
        install.download(src.as_uri(), src.stat().st_size, Path(tmp, "bad.bin"), "0" * 64)
        check("download with wrong checksum refused", False, "was accepted")
    except RuntimeError:
        left = [p.name for p in Path(tmp).iterdir() if p.name.startswith("bad")]
        check("download with wrong checksum refused", not left, f"left behind: {left}")

# 4. the pose check tells single outliers from breaks, and ignores standing still
import cv2  # noqa: E402
import numpy as np  # noqa: E402

from osv2splat.posecheck import find_problems  # noqa: E402

rng = np.random.default_rng(0)
speed = rng.uniform(0.3, 1.5, 30)
speed[10:16] = 0.01  # stands still for a while
t = np.arange(30.0)
path = np.c_[np.cumsum(speed), rng.normal(0, 0.05, 30), np.zeros(30)]
check("pose check: clean path passes", find_problems(t, path) == ([], []), find_problems(t, path))
off = path.copy()
off[20] += [0, 5, 0]
check("pose check: single outlier found", find_problems(t, off) == ([20], []), find_problems(t, off))
cut = path.copy()
cut[22:] += [6, 0, 0]
check("pose check: break found", find_problems(t, cut) == ([], [21]), find_problems(t, cut))

from osv2splat.posecheck import _rotmat, _so3, attitude_residuals  # noqa: E402

turns = [_so3(np.eye(3) + 0.4 * rng.normal(size=(3, 3))) for _ in range(30)]   # camera attitude per frame
W, X = _so3(rng.normal(size=(3, 3))), _rotmat([0.5, 0.5, -0.5, 0.5])
colmap = [W @ q @ X for q in turns]
colmap[12] = _rotmat([np.cos(0.04), 0, np.sin(0.04), 0]) @ colmap[12]           # 4.6° off
res, fit, _ = attitude_residuals(colmap, turns)
check("pose check: turned frame found", list(np.flatnonzero(res > 2.0)) == [12], str(np.round(res, 2)))
_, fit, _ = attitude_residuals(colmap, turns[::-1])
check("pose check: orientation data that does not match is refused", fit > 1.5, f"fit {fit:.2f}°")
from osv2splat.posecheck import lean  # noqa: E402

W0 = _so3(rng.normal(size=(3, 3)))
level = [W0 @ q @ X for q in turns]
tilt5 = _rotmat([np.cos(np.radians(2.5)), np.sin(np.radians(2.5)), 0, 0])        # 5° about x
bent = level[:22] + [tilt5 @ r for r in level[22:]]
leaning = lean(bent, turns, X, (0.0, 0.0, 1.0))
from osv2splat.posecheck import levelling  # noqa: E402

T, _, _ = levelling(level, turns, X, (0.0, 0.0, -1.0))
up_now = np.mean([T @ r @ X.T @ q.T @ np.array([0.0, 0.0, -1.0]) for r, q in zip(level, turns)], axis=0)
look = T @ level[0] @ np.array([0.0, 0.0, 1.0])
check("levelling: up becomes -y, first frame looks along +z",
      np.allclose(up_now / np.linalg.norm(up_now), [0, -1, 0], atol=1e-6) and abs(look[0]) < 1e-6 and look[2] > 0,
      f"up {np.round(up_now, 4)}, look {np.round(look, 4)}")

from osv2splat.posecheck import fit_floor, floor_turn  # noqa: E402

# a tilted room: a floor, a wall and some clutter, cameras walking 1.5 above the floor
tilt = _so3(np.eye(3) + 0.6 * rng.normal(size=(3, 3)))
floor_pts = np.c_[rng.uniform(-5, 5, 3000), np.zeros(3000), rng.uniform(-5, 5, 3000)]
wall_pts = np.c_[rng.uniform(-5, 5, 1500), -rng.uniform(0, 3, 1500), np.full(1500, 5.0)]
clutter = np.c_[rng.uniform(-5, 5, 300), -rng.uniform(0, 3, 300), rng.uniform(-5, 5, 300)]
room = np.r_[floor_pts, wall_pts, clutter] @ tilt.T          # room frame: y down, floor at y = 0
cams = np.c_[np.linspace(-3, 3, 20), np.full(20, -1.5), np.zeros(20)] @ tilt.T
fwd = tilt @ np.array([1.0, 0.0, 0.0])
floor_up = tilt @ np.array([0.0, -1.0, 0.0])
clicks = np.array([[-4, 0, -4], [4, 0, -3], [0, 0, 4]], float) @ tilt.T
T, angle = floor_turn(clicks, cams, fwd, room)
look = T @ fwd
check("set floor: the clicked floor becomes level, the first frame looks along +z",
      np.allclose(T @ floor_up, [0, -1, 0], atol=1e-6) and abs(look[0]) < 1e-6 and look[2] > 0,
      f"up {np.round(T @ floor_up, 4)}, look {np.round(look, 4)}")
try:
    floor_turn(np.array([[0, 0, 0], [1, 0, 0], [2, 0, 1e-4]]) @ tilt.T, cams, fwd)
    check("set floor: three points on a line are refused", False)
except ValueError:
    check("set floor: three points on a line are refused", True)
try:
    floor_turn(np.array([[-4, -1.0, -4], [4, -1.0, -3], [0, -1.0, 4]]) @ tilt.T, cams, fwd, room)   # a table top under the cameras
    check("set floor: a plane with much of the model below it is refused", False)
except ValueError:
    check("set floor: a plane with much of the model below it is refused", True)
stray = clicks.copy()
stray[2] = np.array([0.5, -2.0, 5.0]) @ tilt.T                   # the third click hit the wall
T2, _ = floor_turn(fit_floor(stray, room)[0], cams, fwd, room)
err = np.degrees(np.arccos(np.clip((T2 @ floor_up) @ [0, -1, 0], -1, 1)))
check("set floor: one click on the wall still finds the floor", err < 1.0, f"{err:.2f}° off")

from osv2splat.posecheck import blurred  # noqa: E402

sharp = {f"f{i:05d}": 100.0 + 10 * np.sin(i) for i in range(1, 31)}
sharp["f00012"] = 35.0
check("pose check: blurred frame found", list(blurred(sorted(sharp), sharp)) == ["f00012"])
check("pose check: bent model found", list(np.flatnonzero(leaning > 2.0)) == list(range(22, 30)),
      str(np.round(leaning, 1)))
sharp["f00012"] = 65.0   # not blurred enough to remove, but enough for a keyframe to get a second look
check("frames: keyframe for a second look", list(blurred(sorted(sharp), sharp, 0.7)) == ["f00012"]
      and not blurred(sorted(sharp), sharp))

# frames in turns: a 90° turn between two keyframes gets two frames, at about 30° and 60°
from osv2splat.motion import Attitude, turn_fill  # noqa: E402

ts = np.linspace(0, 2, 101)
yaw = np.clip(ts - 1, 0, 1) * np.pi / 2            # still for 1 s, then 90° in 1 s
rots = [np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]]) for a in yaw]
added = turn_fill(Attitude("test", ts, rots), [0.0, 1.0, 2.0], 30.0)
check("frames: two added in a 90° turn, none while still",
      len(added) == 2 and all(1.0 < t < 2.0 for t in added) and abs(added[0] - 1.33) < 0.05 and abs(added[1] - 1.67) < 0.05,
      str(added))

# COLMAP 4.0.4 for GPU features: only Pascal/Volta on Windows with a CUDA 12.9 driver
from osv2splat import gpu as _gpu  # noqa: E402

_saved = (_gpu._nvidia, _gpu.IS_WIN)
_gpu.IS_WIN = True
wanted = []
for cc, drv in ((6.1, "582.99"), (7.0, "580.10"), (7.5, "582.99"), (6.1, "560.94"), (5.2, "582.99")):
    _gpu._nvidia = {"name": "test", "cc": cc, "driver": drv}
    wanted.append(_gpu.old_gpu_colmap_wanted())
_gpu._nvidia, _gpu.IS_WIN = _saved
check("colmap: 4.0.4 helper only for Pascal/Volta with driver 576+", wanted == [True, True, False, False, False],
      str(wanted))

# debug report: no paths, recording names, user or computer names
import getpass  # noqa: E402

from osv2splat.debugreport import Anonymiser  # noqa: E402

_an = Anonymiser(Path("C:/work/My Project"), [r"D:\Clips\beach day.OSV"])
_t = _an("$ colmap --database_path C:/work/My Project/colmap/database.db; opened beach day.OSV; "
         r"see \\nas\share\x.txt or /Users/someone/a b.mp4, someone@example.org, user " + getpass.getuser())
check("debug report: paths, names and mail left out",
      not re.search(r"work|Clips|beach|nas\\|Users|example|[A-Z]:[\\/]", _t)
      and getpass.getuser().lower() not in _t.lower().replace("<user>", "")
      and "<project>/colmap/database.db" in _t and "<recording>" in _t, _t)

# frame sharpness: a 4 px motion blur must clearly lower the score; the masked part must not count
import types  # noqa: E402

import cv2  # noqa: E402
from osv2splat.extract import Sharpness  # noqa: E402

rng = np.random.default_rng(3)
tex = cv2.GaussianBlur(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8), (0, 0), 1.0)
smeared = cv2.filter2D(tex, -1, np.full((1, 4), 0.25, np.float32))
vinfo = types.SimpleNamespace(kind="video", lenses=[types.SimpleNamespace(width=640, height=480)])
score = Sharpness(vinfo)
check("frames: 4 px blur lowers the sharpness score below 70 %", score(smeared) < 0.7 * score(tex),
      f"{score(smeared) / score(tex):.0%}")
mask = np.full((1024, 2048), 255, np.uint8)
mask[:, :1024] = 0            # the letterboxed preview's left half is masked
half = tex.copy()
half[:, :320] = smeared[:, :320]
check("frames: masked part does not count", abs(Sharpness(vinfo, mask)(half) / Sharpness(vinfo, mask)(tex) - 1) < 0.05)
# two masks: the trainers get the painted one; COLMAP's is grown by the margin and adds the COLMAP-only areas
from osv2splat import geometry as _g  # noqa: E402
from osv2splat.extract import PlainView, align_mask  # noqa: E402

_lens = types.SimpleNamespace(width=1000, height=1000, fx=320.0, fy=320.0, cx=500.0, cy=500.0, k=[0, 0, 0, 0])
_view = _g.View("L0_C", 0, 0.0, 0.0, 90.0, 256)
_paint = np.full((1024, 2048), 255, np.uint8)
_paint[600:, :] = 0                        # below about 15° under the horizon
_sky = np.full((1024, 2048), 255, np.uint8)
_sky[:300, :] = 0                          # sky, for COLMAP only
_tm = _g.theta_max(_lens)
_plain = _g.ViewMaps(_view, _lens, _tm, _paint)
_wide = _g.ViewMaps(_view, _lens, _tm, _paint, align_mask(_paint, _sky), 3.0)
_row = lambda m: 128 + int(np.argmax(m[128:, 128] == 0))   # noqa: E731 - first masked row below the centre
check("masks: without a margin or COLMAP-only areas both are the same", _plain.align_mask is _plain.mask)
check("masks: training mask unchanged by the COLMAP settings", np.array_equal(_wide.mask, _plain.mask))
_shift = _row(_plain.mask) - _row(_wide.align_mask)
_want = _g.margin_px(_view.focal, 3.0)
check("masks: COLMAP's mask grown by the margin", abs(_shift - _want) <= 3, f"{_shift} px, want {_want}")
check("masks: sky masked for COLMAP only", _wide.align_mask[:5, 128].max() == 0 and _wide.mask[:5, 128].min() == 255)
_pv = PlainView(vinfo, 640, _paint, None, 3.0)
check("masks: plain video gets a margin too", (_pv.align_mask == 0).sum() > (_pv.mask == 0).sum())
check("masks: a smaller COLMAP-only mask is scaled to the painted one",
      align_mask(_paint, cv2.resize(_sky, (1024, 512), interpolation=cv2.INTER_NEAREST)).shape == _paint.shape)
from osv2splat.extract import _levels, level_commands  # noqa: E402
cmds = level_commands(0, [0.0, 1.0, 2.0, 3.0], [(0.1,) * 3, (0.1,) * 3, (-0.05, 0.1, 0.1), (-0.05, 0.1, 0.1)])
check("exposure before the LUT: a command only where an offset changes, halfway between frames, per channel",
      len(cmds) == 1 and cmds[0].startswith("1.5000 ") and "romin 0.000000" in cmds[0] and "gomin 0.100000" in cmds[0], cmds)
from osv2splat.tone import WB_STOPS_PER_MIRED, WhiteBalanceLeveler  # noqa: E402
wbl = WhiteBalanceLeveler(np.array([5000.0, 5000.0, 6250.0, 0.0, 2000.0]), 1.0, 0, 5)   # median 200 mired
c1, c3, c4 = wbl.stops(2), wbl.stops(3), wbl.stops(4)
check("white balance: a frame the camera made warmer (higher K) gets blue back and red down; green kept",
      np.allclose(c1, [40 * WB_STOPS_PER_MIRED, 0, -40 * WB_STOPS_PER_MIRED]) and not wbl.stops(0).any(), f"{c1}")
check("white balance: no value no change, far-off values limited to the fitted range",
      not c3.any() and np.allclose(c4, [-40 * WB_STOPS_PER_MIRED, 0, 40 * WB_STOPS_PER_MIRED])
      and WhiteBalanceLeveler(np.array([5000.0, np.nan]), 1.0, 1, 2).kelvin is None, f"{c3} {c4}")
from osv2splat.material import _result, still_ends  # noqa: E402
tt = np.arange(0, 20, 0.1)
check("recording check: standing still at the start and end found in whole seconds",
      still_ends(tt, (tt >= 4.3) & (tt < 15.5)) == (4.0, 3.0) and still_ends(tt, tt < 0) == (0.0, 0.0),
      f"{still_ends(tt, (tt >= 4.3) & (tt < 15.5))}")
rr = _result([{"status": s, "key": k} for s, k in (("good", "a"), ("problem", "b"), ("tip", "c"))], (4.0, 16.0))
check("recording check: problems first, counted per status",
      [c["key"] for c in rr["checks"]] == ["b", "c", "a"] and rr["summary"] == {"problem": 1, "tip": 1, "good": 1}
      and rr["range"] == [4.0, 16.0], f"{rr}")
# colorlevels takes a negative input black point as "find it in the frame"
check("exposure before the LUT: levels stay within 0..1",
      all(0 <= v <= 1 for o in (0.155, -0.155, 0.0) for v in _levels(o)))
from collections import deque  # noqa: E402
from osv2splat.tone import LensMatcher, curves  # noqa: E402
lm = LensMatcher.__new__(LensMatcher)   # strip = left half against right half of a 64 x 64 frame
lm.to_lin, _ = curves(True)
lm.window, lm.limit, lm.ok, lm.last, lm.size = deque(maxlen=7), (0.8, 1.25), True, np.ones(3), (128, 64)
lm.start = lambda: np.full(3, 1.04)   # the pre-pass over the range
ys, xs = np.mgrid[0:64, 0:64].astype(np.float32).reshape(2, 1, -1)
lm.map_a, lm.map_b = (xs, ys), (xs + 64, ys)
strip = cv2.GaussianBlur(rng.integers(20, 200, (64, 64, 3), dtype=np.uint8), (0, 0), 2.0)
brighter = np.clip(255 * ((strip / 255.0) ** 2.4 * 1.06) ** (1 / 2.4), 0, 255).round().astype(np.uint8)
other = cv2.GaussianBlur(rng.integers(20, 200, (64, 64, 3), dtype=np.uint8), (0, 0), 2.0)
r = lm.update(np.hstack([strip, other]))
check("lens match: a strip that does not line up (parallax) is left out", not lm.window, f"{len(lm.window)} kept")
check("lens match: frames before the first measurable one get the start value, asked once",
      abs(r[1] - 1.04) < 1e-9 and lm.start is None, f"{r[1]:.4f}")
r = lm.update(np.hstack([strip, brighter]))
check("lens match: back lens 6 % brighter is measured as 1.06", abs(r[1] - 1.06) < 0.01, f"{r[1]:.4f}")
from osv2splat.motion import Attitude, axis_angle_matrix, turn_blur  # noqa: E402
ts = np.arange(0, 2, 1 / 50)
spin = Attitude("test", ts, [axis_angle_matrix([0, 1.0 * x, 0]) for x in ts])   # turning at 1 rad/s
b = turn_blur(spin, [0.5, 1.0, 5.0], [0.01, 0.002, 0.01], 800, 50)
check("turn blur: 1 rad/s for 1/100 s at 800 px focal is 8 px, 1/500 s 1.6 px, none outside the data",
      abs(b[0] - 8) < 0.01 and abs(b[1] - 1.6) < 0.01 and np.isnan(b[2]), str(b))

# 5. motion data from other cameras, built from their published formats
import struct  # noqa: E402

from osv2splat import motion  # noqa: E402


def klv(key, typ, size, values, fmt):
    data = struct.pack(">" + fmt * len(values), *values)
    return key.encode() + bytes([ord(typ), size]) + struct.pack(">H", len(data) // size) + data + b"\0" * (-len(data) % 4)


def nest(key, body):
    return key.encode() + b"\0\4" + struct.pack(">H", len(body) // 4) + body


q = np.array([0.9, 0.1, -0.3, 0.3])
q = q / np.linalg.norm(q)
cori = klv("SCAL", "s", 2, [32767], "h") + klv("CORI", "s", 8, list(np.round(np.r_[q, q] * 32767).astype(int)), "h")
found = motion.gpmf_streams(nest("DEVC", nest("STRM", cori)))
vals, scal = found.get("CORI", (np.zeros((1, 4)), np.ones(1)))
check("GoPro orientation (CORI) read", vals.shape == (2, 4) and np.allclose(vals[0] / scal[0], q, atol=1e-4),
      str(vals))
# frames by movement: 10 s walking straight, 10 s standing still, 5 s standing and turning 180°
tt = np.arange(0, 25, 0.02)
turn = np.clip((tt - 20) / 5, 0, 1) * np.pi
walk = (tt < 10)
acc = 1.0 + np.where(walk, 0.2 * np.sin(2 * np.pi * 2 * tt), 0.005 * np.sin(2 * np.pi * 3 * tt))
att = motion.Attitude("test", tt, [motion.axis_angle_matrix([0, 0, a]) for a in turn], None, acc)
moments = np.array(motion.movement_plan(att, 0, 25, 1.0, 30.0, 0.5))
check("frames by movement: walking, standing, turning",
      sum(moments < 10.01) in (10, 11) and sum((moments > 10.01) & (moments < 20)) == 0
      and sum(moments >= 20) in (5, 6), str(np.round(moments, 2)))

kept = motion.drop_still(att, list(np.arange(0.0, 25.0, 1.0)), 30.0)
check("keyframes while standing still left out",
      [k for k in kept if k < 10] == list(np.arange(0.0, 10.0, 1.0)) and not [k for k in kept if 10 < k < 20]
      and 4 <= len([k for k in kept if k >= 20]) <= 6, str(kept))

spin = motion.integrate_gyro(np.linspace(0, 1, 101), [[0, 0, np.pi / 2]] * 101)[-1]
check("gyro integrated", np.allclose(spin, motion.axis_angle_matrix([0, 0, np.pi / 2]), atol=1e-6))

# 6. update zips: a release is read, anything else is refused
import zipfile  # noqa: E402

from osv2splat import update  # noqa: E402

check("update: versions in order", update.version_key("1.1.0-beta.5") < update.version_key("1.1.0")
      < update.version_key("1.1.1") and update.version_key("1.1.0-beta.2") < update.version_key("1.1.0-beta.10"))
with tempfile.TemporaryDirectory() as tmp:
    good = Path(tmp, "good.zip")
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("roundworks-9.9.9/osv2splat/__init__.py", '__version__ = "9.9.9"\n')
        z.writestr("roundworks-9.9.9/README.md", "x")
    info = update.inspect(good)
    check("update: release zip read", info["version"] == "9.9.9" and info["newer"] and info["files"] == 2, info)
    bad = Path(tmp, "bad.zip")
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("roundworks-9.9.9/osv2splat/__init__.py", '__version__ = "9.9.9"\n')
        z.writestr("roundworks-9.9.9/../../evil.py", "x")
    try:
        update.inspect(bad)
        check("update: path leaving the folder refused", False, "was accepted")
    except ValueError:
        check("update: path leaving the folder refused", True)
    other = Path(tmp, "other.zip")
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("something/else.txt", "x")
    try:
        update.inspect(other)
        check("update: other zip refused", False, "was accepted")
    except ValueError:
        check("update: other zip refused", True)

# 6b. image pairs, time estimates, colour profile, queue folders
import tempfile  # noqa: E402

from osv2splat import geometry as g, runqueue, timing  # noqa: E402
from osv2splat.colmap_run import count_pairs, make_pairs  # noqa: E402
from osv2splat.osv import colour_profile  # noqa: E402

ok = True
for lenses in ((0, 1), (0,)):
    views = g.make_views("standard", 1600, lenses)
    vmeta = [{"name": v.name, "lens": v.lens, "yaw": v.yaw, "pitch": v.pitch, "fov": v.fov, "size": v.size} for v in views]
    for n in (1, 5, 30):
        meta = {"views": vmeta, "count": n, "frames": [{"index": i} for i in range(1, n + 1)]}
        ok = ok and count_pairs(views, n) == len(make_pairs(meta, 8))
check("pair count matches the pair list", ok)
from osv2splat.colmap_run import match_estimate  # noqa: E402
est = match_estimate(views, 30)
from osv2splat import versions  # noqa: E402
check("versions: newer ones are told apart",
      versions.newer("4.3", "4.2.1") and versions.newer("0.10.0", "0.9.9") and not versions.newer("4.2.1", "4.2.1")
      and not versions.newer("4.2", "4.2.0"))
import numpy as np  # noqa: E402

from osv2splat import automask, quality  # noqa: E402
sc = np.zeros((256, 512), np.float32)
sc[200:204, 200:320] = 1.0          # a steady outline below the horizon (a head)
sc[:, 128] = 1.0                    # a lens seam, steady all the way up
m = automask.mask_from(sc)
check("auto mask: filled below a steady outline, seams left out",
      m[240, 260] == 1 and m[100, 260] == 0 and m[240, 60] == 0 and m[150, 128] == 0)
ang = np.radians(20)
Rz = np.array([[np.cos(ang), 0, np.sin(ang)], [0, 1, 0], [-np.sin(ang), 0, np.cos(ang)]])
pic = np.zeros((64, 128), np.uint8)
pic[40:50, 60:70] = 255
back = automask._turn(automask._turn(pic, Rz, cv2.INTER_NEAREST), Rz.T, cv2.INTER_NEAREST)
moved = automask._turn(pic, Rz, cv2.INTER_NEAREST)
check("auto mask: turning a view there and back keeps it, one way moves it",
      (back == pic).mean() > 0.995 and (moved != pic).any())
a_img = np.full((8, 8, 3), 100, np.uint8)
check("quality: PSNR of a picture with itself is the top value, a different one lower",
      quality.psnr(a_img, a_img, np.ones((8, 8), bool)) == 99.0
      and 10 < quality.psnr(a_img, a_img + 20, np.ones((8, 8), bool)) < 30)
check("disk: a run with training needs more space than one without",
      timing.disk_need({"stages": ["extract", "colmap", "train"], "images": 300, "out_mp": 2.56})
      > timing.disk_need({"stages": ["extract", "colmap"], "images": 300, "out_mp": 2.56}) > 0)
from osv2splat.colmap_run import features_key  # noqa: E402
with tempfile.TemporaryDirectory() as tmp:
    proj = Path(tmp)
    (proj / "images" / "L0_C").mkdir(parents=True)
    (proj / "colmap").mkdir()
    img = proj / "images" / "L0_C" / "L0_C_f00001.jpg"
    img.write_bytes(b"a")
    (proj / "colmap" / "image_list.txt").write_text("L0_C/L0_C_f00001.jpg\n")
    k1 = features_key(proj, proj / "colmap", "COLMAP 4.2.1", False, 1600, "0", None)
    k2 = features_key(proj, proj / "colmap", "COLMAP 4.2.1", False, 1600, "0", None)
    img.write_bytes(b"bb")
    k3 = features_key(proj, proj / "colmap", "COLMAP 4.2.1", False, 1600, "0", None)
    check("features are reused only while the images stay the same", k1 == k2 != k3)
check("loop search lies between video pairs and every pair",
      est["sequential"] < est["loop"] <= est["exhaustive"])

u = {"stages": ["extract", "colmap"], "frames": 30, "images": 300, "decoded": 30, "in_mp": 29.5, "mode": "keyframes",
     "decoder": "cpu", "out_mp": 2.56, "pairs": 3600.0, "device": "cpu", "mapper": "global", "pose_check": True}
dark = timing.built_in("matching", {**u, "keypoints": timing.KEYPOINTS / 2})
check("matching estimate grows with the square of keypoints",
      abs(timing.built_in("matching", u) / dark - 4) < 1e-6)
with tempfile.TemporaryDirectory() as tmp:
    timing.HISTORY = Path(tmp, "timings.jsonl")
    before = timing.estimate(u)
    rec = timing.Recorder()
    rec.add("features", 2 * timing.built_in("features", u), images=300, out_mp=2.56, device="cpu")
    with open(timing.HISTORY, "w") as f:
        f.write(json.dumps({"machine": timing.hardware()["id"], "steps": rec.steps}) + "\n")
    after = timing.estimate(u)
    check("estimate learns from a finished run", not before["learned"]
          and abs((after["colmap"][0] - before["colmap"][0]) - timing.built_in("features", u) * timing.SPREAD["features"][0]) < 1e-6)
    steps = timing.plan_steps(u)
    live = timing.Recorder()
    full = timing.remaining(steps, live, {"extract": 0.0, "colmap": 0.0})
    live.add("frames", steps[0]["est"])
    live.add("features", 3 * steps[1]["est"], images=300, out_mp=2.56, device="cpu")
    later = timing.remaining(steps, live, {"extract": 1.0, "colmap": 0.36})
    rest = sum(s["est"] for s in steps[2:])
    on_time = timing.Recorder()
    on_time.add("frames", steps[0]["est"])
    on_time.add("features", steps[1]["est"], images=300, out_mp=2.56, device="cpu")
    planned = timing.remaining(steps, on_time, {"extract": 1.0, "colmap": 0.36})
    check("time left adapts to a slow step", later > rest and later > planned and full > planned,
          f"full {full:.0f}, on time {planned:.0f}, slow {later:.0f}, rest {rest:.0f}")


def pb(field, value):
    """- one protobuf field: an int (varint) or bytes (length-delimited)"""
    def var(n):
        out = b""
        while True:
            b = n & 0x7F
            n >>= 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out
    if isinstance(value, int):
        return var(field << 3) + var(value)
    return var(field << 3 | 2) + var(len(value)) + value


check("colour profile: D-Log M read", colour_profile(pb(2, pb(4, pb(1, 19)))) == "dlog")
check("colour profile: normal colours read", colour_profile(pb(2, pb(4, b""))) == "normal")
check("colour profile: unknown value left open", colour_profile(pb(2, pb(4, pb(1, 7)))) == "")

with tempfile.TemporaryDirectory() as tmp:
    runqueue.QUEUE_FILE = Path(tmp, "queue.json")
    runqueue.MASK_DIR = Path(tmp, "masks")
    used = Path(tmp, "used")
    used.mkdir()
    (used / "project.json").write_text("{}")
    a = runqueue.add("x.OSV", Path(tmp, "p"), {}, None, None, "a")
    b = runqueue.add("x.OSV", Path(tmp, "p"), {}, None, None, "b")
    c = runqueue.add("x.OSV", used, {}, None, None, "c")
    check("queue: every entry gets its own folder",
          [Path(e["project"]).name for e in (a, b, c)] == ["p", "p_2", "used_2"])
    check("queue: only Frames and COLMAP", a["options"]["stages"] == ["extract", "colmap"])
    d = runqueue.add("x.OSV", Path(tmp, "q"), {}, b"mask", None, "d", b"colmap")
    check("queue: COLMAP-only mask kept beside the mask",
          d.get("mask_colmap") and (runqueue.MASK_DIR / f"{d['id']}_colmap.png").read_bytes() == b"colmap")
    runqueue.remove(d["id"])
    check("queue: removing an entry drops both masks", not any(runqueue.MASK_DIR.glob(f"{d['id']}*")))

# 7. the server starts and answers
env = dict(os.environ, OSV2SPLAT_NO_BROWSER="1", OSV2SPLAT_PORT="8890", PYTHONUNBUFFERED="1",
           OSV2SPLAT_NO_QUEUE="1")   # never start the user's queued runs from a test
srv = subprocess.Popen([sys.executable, "-m", "osv2splat.server"], cwd=str(ROOT), env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
port = None
deadline = time.time() + 60
while time.time() < deadline:
    line = srv.stdout.readline()
    if not line:
        break
    m = re.search(r"running at http://127\.0\.0\.1:(\d+)/", line)
    if m:
        port = int(m.group(1))
        break
check("server starts", port is not None)


def request(method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


try:
    if port:
        status, data = request("GET", "/")
        check("page loads", status == 200 and b"Roundworks" in data, status)

        status, data = request("GET", "/api/status")
        ok = status == 200 and json.loads(data).get("version") == osv2splat.__version__
        check("status reports the version", ok, status)

        status, _ = request("GET", "/api/status", {"Host": "attacker.example"})
        check("foreign Host refused", status == 403, status)

        status, _ = request("GET", "/api/status", {"Sec-Fetch-Site": "cross-site"})
        check("cross-site request refused", status == 403, status)

        status, _ = request("POST", "/api/settings", {"Origin": "http://attacker.example",
                                                      "Content-Type": "application/json"}, b"{}")
        check("foreign Origin refused", status == 403, status)

        status, _ = request("GET", "/../README.md")
        check("no files outside static/", status == 404, status)
finally:
    if os.name == "nt":
        # a venv's python.exe is a launcher that starts the real interpreter as a child: end both
        subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"], capture_output=True)
    srv.terminate()
    try:
        srv.wait(10)
    except subprocess.TimeoutExpired:
        srv.kill()

if failures:
    sys.exit(f"\n{len(failures)} check(s) failed: " + ", ".join(failures))
print("\nAll checks passed.")
