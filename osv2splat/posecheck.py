"""Pose check after COLMAP: frames whose pose does not fit, so the splat gets no offset.

What counts as wrong, per frame (all views of a frame move together):
- turned away from the camera's own orientation: the Osmo 360 records its attitude for every
  video frame (gyro + accelerometer). It agrees with COLMAP to ~0.4°; more than 2° is wrong.
- out and back: a jump off the camera path and straight back (speed per second, so uneven frame
  spacing does not count)
- held by too few points: fewer than 20 % of a normal frame's points, or points that miss it
  by more than 3 px (COLMAP's own numbers; works for every video)
- off the expected position: far from a curve through its neighbours in time. That estimate is too
  rough to delete for (median ~13 % of a step, up to ~150 % where the walk changes), so such
  frames are only placed again.

What happens:
- wrong frames are placed again on their own against the fixed rest of the model
  (image_deleter + image_registrator, about a second); still wrong -> removed
- a jump after which the path goes on normally is a break between two parts of the model:
  the smaller part is removed, if it is at most a third of the frames, else only a warning
- a bent model: with orientation levelled by gravity (Osmo 360), "up" mapped through every frame
  stays put unless the model bends; frames leaning more than 2° from the rest are removed, up to
  a third of the frames, else only a warning
- after frames are placed again, COLMAP adds the 3D points again (poses unchanged)
- never two neighbouring frames removed as single outliers, at most 10 % of the frames
- removed images and masks move to images_removed/, the reasons to removed_frames.txt;
  the next COLMAP run puts them back first

Command line, for projects made before the check existed:
    python -m osv2splat.posecheck PROJECT [--dry-run]
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import shutil
import struct
import sys
import threading
from pathlib import Path

import numpy as np

from .colmap_run import _rotmat, count_points, read_images_bin, run_cmd
from .tools import tool_env, tool_path

MIN_CHECK_FRAMES = 8     # fewer frames say nothing about what a normal step is
JUMP = 3.0               # a step faster than this many times the steps around it is a jump
WINDOW = 4               # steps on either side that set the local speed
ROT_MAX_DEG = 2.0        # COLMAP vs the camera's attitude; clean models agree within ~1°
ATT_FIT_MAX = 1.5        # orientation data that fits COLMAP worse than this (median) is not used to judge frames
LEVEL_FIT_MAX = 4.0      # ... but still levels the model up to this: gravity is averaged over every frame,
                         # while a wrong data source is off by tens of degrees
LEVEL_SPREAD_MAX = 2.0   # and only when the frames agree on "up" within this (median)
BEND_MAX_DEG = 2.0       # a stretch of the model leaning further than this from the rest is bent
FEW_POINTS = 0.2         # a frame held by fewer points than this share of a normal frame is weak
MISS_PX = 3.0            # a frame whose points miss it by more than this (median) is wrong
BLURRY = 0.5             # a frame less sharp than this share of the frames around it is blurred
ATT_WINDOW = 5           # frames on either side that align the camera's attitude locally (drift)
OFF_PATH = 0.75          # this share of a local step off the expected position: placed again
MAX_OUTLIERS = 0.10      # at most this share of the frames is removed as single outliers
MAX_BREAK_PART = 1 / 3   # a part cut off by a break is removed only up to this share
REMOVED = "images_removed"
GROUP_GAP = 1e6          # seconds between recordings of one project, so each path stays in one piece
FRAME_RE = re.compile(r"_(f\d{5})\.jpg$")


def frame_key(name: str) -> str | None:
    """- 'L0_C/L0_C_f00007.jpg' -> 'f00007'"""
    m = FRAME_RE.search(name)
    return m.group(1) if m else None


def frame_path(model: Path, times: dict):
    """Registered frames in recording order: (keys, times, centres, rotations).
    - a frame's centre is the mean of its views' centres (equal with a fixed rig)
    - rotation: camera-to-world of one view that (nearly) every frame has, None where it is missing"""
    groups, rots, views = {}, {}, {}
    for name, (q, t) in read_images_bin(model / "images.bin").items():
        key = frame_key(name)
        if key is None:
            continue
        view = re.split(r"[\\/]", name, maxsplit=1)[0]
        R = _rotmat(q)
        groups.setdefault(key, []).append(-R.T @ np.array(t))
        rots.setdefault(key, {})[view] = R.T
        views[view] = views.get(view, 0) + 1
    ref = min(views, key=lambda v: (-views[v], v)) if views else None
    keys = sorted(groups, key=lambda k: (times.get(k, int(k[1:])), k))
    return (keys, np.array([float(times.get(k, int(k[1:]))) for k in keys]),
            np.array([np.mean(groups[k], axis=0) for k in keys]).reshape(-1, 3),
            [rots[k].get(ref) for k in keys])


def find_problems(t, C):
    """Jumps on a camera path.
    - t: times in seconds (ascending), C: camera centres, both in recording order
    - returns (outliers, breaks): frames out and back again, step positions i (between frame i and i+1)
    """
    n = len(C)
    if n < MIN_CHECK_FRAMES:
        return [], []
    dt = np.maximum(np.diff(t), 1e-3)
    speed = np.linalg.norm(np.diff(C, axis=0), axis=1) / dt
    floor = 0.25 * float(np.median(speed))  # standing still must not turn every small step into a jump

    def limit(i):
        # a jump is faster than the steps before it AND after it; a change of pace matches one side
        sides = [s for s in (speed[max(0, i - WINDOW):i], speed[i + 1:i + 1 + WINDOW]) if len(s)]
        return JUMP * max([float(np.median(s)) for s in sides] + [floor])

    jump = [speed[i] > limit(i) for i in range(n - 1)]
    outliers = []
    for k in range(1, n - 1):
        if jump[k - 1] and jump[k]:
            bridge = np.linalg.norm(C[k + 1] - C[k - 1]) / max(t[k + 1] - t[k - 1], 1e-3)
            if bridge <= JUMP * max(float(np.median(speed)), floor):
                outliers.append(k)
    used = {k - 1 for k in outliers} | set(outliers)
    breaks = [i for i in range(n - 1) if jump[i] and i not in used]
    return outliers, breaks


def off_path(t, C):
    """- distance of every frame from the position its neighbours predict for its time,
      in local steps (nan where a side has no neighbour)
    - prediction: a curve (quadratic in time) through up to two frames on either side"""
    n = len(C)
    out = np.full(n, np.nan)
    steps = np.linalg.norm(np.diff(C, axis=0), axis=1)
    floor = 0.25 * float(np.median(steps)) if len(steps) else 0.0
    for k in range(1, n - 1):
        idx = [j for j in (k - 2, k - 1, k + 1, k + 2) if 0 <= j < n]
        coef = np.polyfit(t[idx], C[idx], 2 if len(idx) >= 4 else 1)
        guess = np.array([np.polyval(coef[:, d], t[k]) for d in range(3)])
        local = max(float(np.median(steps[max(0, k - 2):k + 2])), floor, 1e-9)
        out[k] = np.linalg.norm(C[k] - guess) / local
    return out


def _so3(M):
    """- nearest rotation matrix"""
    U, _, Vt = np.linalg.svd(M)
    return U @ np.diag([1.0, 1.0, np.sign(np.linalg.det(U @ Vt))]) @ Vt


def _angle(A, B):
    return float(np.degrees(np.arccos(np.clip((np.trace(A @ B.T) - 1) / 2, -1, 1))))


def attitude_residuals(R, Q):
    """How far each frame's COLMAP rotation is from the camera's own attitude, in degrees.
    - R: camera-to-world rotations from COLMAP, Q: the camera's attitude matrices (None = missing)
    - camera and COLMAP differ by a fixed turn on each side: R ≈ W · Q · X. X (body to view) is
      solved once; W (COLMAP world to the camera's world) per frame from its neighbours, without the
      frame itself, so slow gyro drift does not count
    - returns (residuals, fit, X): nan where either is missing; fit = median over all frames
      (inf when too few frames have both)"""
    ok = [i for i in range(len(R)) if R[i] is not None and Q[i] is not None]
    res = np.full(len(R), np.nan)
    if len(ok) < MIN_CHECK_FRAMES:
        return res, float("inf"), np.eye(3)
    best = None
    for perm in itertools.permutations(range(3)):   # every axis order as a start, the best one wins
        for signs in itertools.product((1.0, -1.0), repeat=3):
            X = np.zeros((3, 3))
            X[range(3), perm] = signs
            if np.linalg.det(X) < 0:
                continue
            use = ok
            for it in range(12):
                W = _so3(sum(R[i] @ X.T @ Q[i].T for i in use))
                X = _so3(sum(Q[i].T @ W.T @ R[i] for i in use))
                err = {i: _angle(R[i], W @ Q[i] @ X) for i in ok}
                if it >= 4:  # leave wrong frames out of the fit
                    med = float(np.median(list(err.values())))
                    use = [i for i in ok if err[i] <= max(3 * med, ROT_MAX_DEG)] or ok
            score = float(np.median(list(err.values())))
            if best is None or score < best[0]:
                best = (score, X)
    X = best[1]
    for k in ok:
        near = [i for i in ok if i != k and abs(i - k) <= ATT_WINDOW]
        W = _so3(sum(R[i] @ X.T @ Q[i].T for i in near))
        res[k] = _angle(R[k], W @ Q[k] @ X)
    return res, float(np.nanmedian(res)), X


def lean(R, Q, X, up):
    """How far each frame's "up" leans away from the model's usual up, in degrees.
    - the camera's world is levelled by gravity, which does not drift; mapped into COLMAP's world
      through each frame, "up" stays put unless the model bends
    - smoothed over two frames on either side, so a single turned frame (caught elsewhere) is no bend"""
    ok = [i for i in range(len(R)) if R[i] is not None and Q[i] is not None]
    out = np.full(len(R), np.nan)
    if len(ok) < MIN_CHECK_FRAMES:
        return out
    ups = {i: R[i] @ X.T @ Q[i].T @ np.asarray(up, float) for i in ok}
    mid = np.median(np.array(list(ups.values())), axis=0)
    mid /= np.linalg.norm(mid)
    raw = {i: float(np.degrees(np.arccos(np.clip(ups[i] @ mid, -1, 1)))) for i in ok}
    for i in ok:
        out[i] = float(np.median([raw[j] for j in ok if abs(j - i) <= 2]))
    return out


_PARAMS = {0: 3, 1: 4, 2: 4, 3: 5, 4: 8, 5: 8}   # COLMAP camera model id -> number of parameters


def _project(model, p, Xc):
    """- pixel positions of camera-space points for the camera models Roundworks uses"""
    x, y = Xc[:, 0] / Xc[:, 2], Xc[:, 1] / Xc[:, 2]
    if model == 0:
        return np.c_[p[0] * x + p[1], p[0] * y + p[2]]
    if model == 1:
        return np.c_[p[0] * x + p[2], p[1] * y + p[3]]
    r2 = x * x + y * y
    d = 1 + p[3] * r2 + (p[4] * r2 * r2 if model == 3 else 0)
    if model in (2, 3):
        return np.c_[p[0] * x * d + p[1], p[0] * y * d + p[2]]
    return None


def frame_support(model: Path):
    """How well COLMAP's own points hold each frame: {frame key: (points seen, median miss in px)}.
    - a frame seen through few points is only loosely anchored, and wrong more often (the frame of
      a real 2.5° error was held by 8 % of a normal frame's points)"""
    cams = {}
    with open(model / "cameras.bin", "rb") as f:
        for _ in range(struct.unpack("<Q", f.read(8))[0]):
            cid, kind = struct.unpack("<ii", f.read(8))
            f.read(16)
            cams[cid] = (kind, struct.unpack(f"<{_PARAMS.get(kind, 0)}d", f.read(8 * _PARAMS.get(kind, 0))))
    xyz = {}
    with open(model / "points3D.bin", "rb") as f:
        for _ in range(struct.unpack("<Q", f.read(8))[0]):
            pid = struct.unpack("<Q", f.read(8))[0]
            xyz[pid] = struct.unpack("<3d", f.read(24))
            f.read(11)
            f.seek(struct.unpack("<Q", f.read(8))[0] * 8, 1)
    seen, miss = {}, {}
    obs_t = np.dtype([("x", "<f8"), ("y", "<f8"), ("id", "<i8")])
    with open(model / "images.bin", "rb") as f:
        for _ in range(struct.unpack("<Q", f.read(8))[0]):
            f.read(4)
            q = struct.unpack("<4d", f.read(32))
            t = np.array(struct.unpack("<3d", f.read(24)))
            cid = struct.unpack("<i", f.read(4))[0]
            name = b""
            while (ch := f.read(1)) != b"\x00":
                name += ch
            obs = np.frombuffer(f.read(24 * struct.unpack("<Q", f.read(8))[0]), dtype=obs_t)
            key = frame_key(name.decode())
            if key is None:
                continue
            obs = obs[[i in xyz for i in obs["id"]]] if len(obs) else obs
            seen[key] = seen.get(key, 0) + len(obs)
            kind, par = cams.get(cid, (-1, ()))
            if len(obs) and kind in (0, 1, 2, 3):
                X = np.array([xyz[i] for i in obs["id"]])
                uv = _project(kind, par, X @ _rotmat(q).T + t)
                miss.setdefault(key, []).extend(np.linalg.norm(uv - np.c_[obs["x"], obs["y"]], axis=1))
    return {k: (seen[k], float(np.median(miss[k])) if miss.get(k) else 0.0) for k in seen}


def frame_sharpness(project: Path, keys):
    """- sharpness of every frame (variance of the Laplacian inside the mask, half size, median over
      its views); comparable between frames of one project only"""
    import cv2
    from .tools import imread
    out = {}
    for img in (project / "images").glob("*/*.jpg"):
        key = frame_key(img.name)
        if key not in keys:
            continue
        g = imread(img, cv2.IMREAD_GRAYSCALE)
        if g is None:
            continue
        g = cv2.resize(g, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        lap = cv2.Laplacian(g, cv2.CV_32F)
        mask = project / "masks" / img.parent.name / (img.stem + ".png")
        m = imread(mask, cv2.IMREAD_GRAYSCALE) if mask.exists() else None
        if m is not None:
            m = cv2.resize(m, (g.shape[1], g.shape[0]), interpolation=cv2.INTER_NEAREST) > 127
        v = float(lap[m].var()) if m is not None and m.sum() > 100 else float(lap.var())
        out.setdefault(key, []).append(v)
    return {k: float(np.median(v)) for k, v in out.items()}


def blurred(keys, sharp, below=BLURRY):
    """- {frame key: share of the sharpness around it} for frames under `below`; walking speed and
      light change slowly, so a frame is compared with the five on either side"""
    vals = [sharp.get(k) for k in keys]
    out = {}
    for i, v in enumerate(vals):
        near = [x for x in vals[max(0, i - 5):i] + vals[i + 1:i + 6] if x]
        if v is not None and len(near) >= 4:
            share = v / max(float(np.median(near)), 1e-9)
            if share < below:
                out[keys[i]] = share
    return out


def _turn(a, b):
    """- rotation taking unit vector a onto unit vector b"""
    a, b = np.asarray(a, float), np.asarray(b, float)
    v, c = np.cross(a, b), float(a @ b)
    if np.linalg.norm(v) < 1e-12:
        if c > 0:
            return np.eye(3)
        axis = np.cross(a, [1.0, 0, 0] if abs(a[0]) < 0.9 else [0, 1.0, 0])
        axis /= np.linalg.norm(axis)
        return 2 * np.outer(axis, axis) - np.eye(3)       # half turn
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K / (1 + c)


def _quat_of(M):
    """- rotation matrix -> quaternion [w, x, y, z]"""
    w = np.sqrt(max(0.0, 1 + M[0, 0] + M[1, 1] + M[2, 2])) / 2
    x = np.copysign(np.sqrt(max(0.0, 1 + M[0, 0] - M[1, 1] - M[2, 2])) / 2, M[2, 1] - M[1, 2])
    y = np.copysign(np.sqrt(max(0.0, 1 - M[0, 0] + M[1, 1] - M[2, 2])) / 2, M[0, 2] - M[2, 0])
    z = np.copysign(np.sqrt(max(0.0, 1 - M[0, 0] - M[1, 1] + M[2, 2])) / 2, M[1, 0] - M[0, 1])
    q = np.array([w, x, y, z])
    return q / np.linalg.norm(q)


def levelling(R, Q, X, up):
    """Turn that puts a model upright: gravity along +y (COLMAP's convention, an upright camera's
    y axis points down), and the first frame looking along +z.
    - returns (turn, angle in degrees, spread in degrees of "up" over the frames)"""
    ok = [i for i in range(len(R)) if R[i] is not None and Q[i] is not None]
    ups = np.array([R[i] @ X.T @ Q[i].T @ np.asarray(up, float) for i in ok])
    u = ups.mean(axis=0)
    u /= np.linalg.norm(u)
    spread = float(np.median(np.degrees(np.arccos(np.clip(ups @ u, -1, 1)))))
    A = _turn(u, [0.0, -1.0, 0.0])
    f = A @ R[ok[0]] @ np.array([0.0, 0.0, 1.0])       # where the first frame looks, after levelling
    f[1] = 0.0
    B = _turn(f / np.linalg.norm(f), [0.0, 0.0, 1.0]) if np.linalg.norm(f) > 1e-6 else np.eye(3)
    T = B @ A
    return T, float(np.degrees(np.arccos(np.clip((np.trace(A) - 1) / 2, -1, 1)))), spread


FLOOR_BACKUP = Path("colmap") / "sparse_before_floor"
FLOOR_BELOW_MAX = 0.2   # a floor has few points under it (a real one: 1-6 %); a plane through the room has many


def fit_floor(picks, cloud, seed=0):
    """- candidate floor planes near three clicked points, best first: the flattest large set of model
      points around all three clicks, then around each two of them, so one click that hit a chair or a
      wall does no harm; each candidate is three points on its plane (for floor_turn)
    - the clicks themselves come last, and alone when the cloud says nothing"""
    p = np.asarray(picks, float).reshape(3, 3)
    xyz = np.asarray(cloud, float)
    if len(xyz) < 50:
        return [p]
    ext = float(np.linalg.norm(np.percentile(xyz, 95, axis=0) - np.percentile(xyz, 5, axis=0)))
    r, tol = 0.2 * ext, 0.01 * ext
    dist = np.linalg.norm(xyz[:, None, :] - p[None], axis=2)
    rng = np.random.default_rng(seed)
    found = []
    for sub in ((0, 1, 2), (0, 1), (0, 2), (1, 2)):
        near = xyz[np.min(dist[:, sub], axis=1) < r]
        if len(near) < 30:
            continue
        best, best_n = None, 0
        for _ in range(300):
            a, b, c = near[rng.choice(len(near), 3, replace=False)]
            n = np.cross(b - a, c - a)
            if np.linalg.norm(n) < 1e-12:
                continue
            n /= np.linalg.norm(n)
            if np.any(np.abs((p[list(sub)] - a) @ n) > 3 * tol):
                continue        # every click of this set lies on the plane
            k = int(np.sum(np.abs((near - a) @ n) < tol))
            if k > best_n:
                best, best_n = (a, n), k
        if best is None:
            continue
        a, n = best
        inl = near[np.abs((near - a) @ n) < tol]
        m = inl.mean(axis=0)
        n = np.linalg.svd(inl - m)[2][2]        # least squares over the plane's points
        u = np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0])
        u /= np.linalg.norm(u)
        found.append((len(sub), best_n, np.array([m, m + u, m + np.cross(n, u)])))
    # all three clicks on one flat area wins, unless that area is small next to the one under two of
    # them (then one click missed the floor); otherwise the largest flat area under two of them
    most = max((f[1] for f in found), default=0)
    found.sort(key=lambda f: (f[0] == 3 and f[1] >= max(30, 0.5 * most), f[1]), reverse=True)
    return [f[2] for f in found] + [p]


def floor_turn(points, centres, first_forward, cloud=None):
    """- rotation that makes the plane through three picked points the floor: its normal, on the
      cameras' side, becomes up (-y), and the first frame looks along +z, as the automatic levelling does
    - returns (turn, angle in degrees)"""
    p = np.asarray(points, float).reshape(3, 3)
    n = np.cross(p[1] - p[0], p[2] - p[0])
    span = max(np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[0]), np.linalg.norm(p[2] - p[1]))
    if span < 1e-9 or np.linalg.norm(n) < 0.05 * span * span:
        raise ValueError("The three points lie almost on one line. Pick them farther apart, like a triangle.")
    n /= np.linalg.norm(n)
    if (np.mean(np.asarray(centres, float), axis=0) - p.mean(axis=0)) @ n < 0:
        n = -n          # the cameras are above the floor
    if cloud is not None and len(cloud):
        h = (np.asarray(cloud, float) - p.mean(axis=0)) @ n
        tol = 0.01 * float(np.ptp(h)) if np.ptp(h) > 0 else 0.0
        below = float((h < -tol).mean())
        if below > FLOOR_BELOW_MAX:
            raise ValueError(f"These three points do not look like the floor: {below * 100:.0f} % of the model's "
                             "points lie below them. Turn the view so you see the floor and pick points on it, "
                             "far apart.")
    A = _turn(n, [0.0, -1.0, 0.0])
    f = A @ np.asarray(first_forward, float)
    f[1] = 0.0
    B = _turn(f / np.linalg.norm(f), [0.0, 0.0, 1.0]) if np.linalg.norm(f) > 1e-6 else np.eye(3)
    T = B @ A
    return T, float(np.degrees(np.arccos(np.clip((np.trace(A) - 1) / 2, -1, 1))))


def set_floor(project: Path, points=None, undo=False, log=print):
    """- turn the project's model (sparse/0) so the picked floor is down; the first time, the model as
      it was is kept in colmap/sparse_before_floor, which undo puts back
    - also writes points3D.ply again; returns {"angle": degrees} or {"undone": True}"""
    project = Path(project)
    say = log
    log = lambda m, verbose=False: None if verbose else say(m)   # noqa: E731 - run_cmd's log takes verbose
    model, backup = project / "sparse" / "0", project / FLOOR_BACKUP
    colmap, env = tool_env("colmap", tool_path("colmap"))
    if undo:
        if not (backup / "images.bin").exists():
            raise ValueError("There is no earlier floor to go back to.")
        shutil.rmtree(model)
        shutil.copytree(backup, model)
        shutil.rmtree(backup)
        res = {"undone": True}
    else:
        if not (model / "images.bin").exists():
            raise ValueError("This project has no COLMAP model yet.")
        keys, _, C, R = frame_path(model, {})
        first = next((r for r in R if r is not None), None)
        from .colmap_run import read_points_xyz
        cloud = read_points_xyz(model / "points3D.bin")
        floor_turn(points, C, [0.0, 0.0, 1.0])      # the clicks themselves must span a triangle
        fwd = first[:, 2] if first is not None else [0.0, 0.0, 1.0]
        T, problem = None, None
        for cand in fit_floor(points, cloud):
            try:
                T, angle = floor_turn(cand, C, fwd, cloud)
                break
            except ValueError as e:
                problem = problem or e
        if T is None:
            raise problem
        if not (backup / "images.bin").exists():
            if backup.exists():
                shutil.rmtree(backup)
            shutil.copytree(model, backup)
        tmp = project / "sparse" / "0_floor"
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        tf = tmp / "floor.txt"
        tf.write_text("1 " + " ".join(f"{v:.17g}" for v in _quat_of(T)) + " 0 0 0\n")   # scale, quaternion, shift
        run_cmd([colmap, "model_transformer", "--input_path", model, "--output_path", tmp, "--transform_path", tf],
                log, threading.Event(), env=env)
        tf.unlink()
        shutil.rmtree(model)
        tmp.rename(model)
        res = {"angle": round(angle, 1)}
    try:
        run_cmd([colmap, "model_converter", "--input_path", model, "--output_path", project / "points3D.ply",
                 "--output_type", "PLY"], log, threading.Event(), env=env)
    except RuntimeError as e:
        log(f"Skipped PLY export: {e}")
    return res


def parts(n, breaks):
    """- frame ranges between breaks, largest first"""
    edges = [0, *[b + 1 for b in breaks], n]
    return sorted((range(a, b) for a, b in zip(edges, edges[1:]) if b > a), key=len, reverse=True)


def load_attitudes(project: Path, times: dict):
    """- (source label, [{frame key: orientation}, ...]) from the recording the project was made
      from, or (reason, []) when there is none"""
    try:
        from . import motion
        from .osv import probe
        source = json.loads((project / "project.json").read_text()).get("source")
        if not source or not Path(source).is_file():
            return "the recording is no longer where the project was made from", []
        found = motion.read_attitudes(source, probe(source).fps)
    except Exception:  # noqa: BLE001 - the check works without the camera's attitude, only less strictly
        return "the recording could not be read", []
    if not found:
        return "the recording has no orientation data", []
    keys = list(times)
    out = []
    for att in found:
        Rs = att.at([float(times[k]) for k in keys])
        frames = {k: r for k, r in zip(keys, Rs) if r is not None}
        if frames:
            out.append((frames, att.up))
    return found[0].source, out


class PoseCheck:
    """- runs the check on one model and keeps track of what it did"""

    def __init__(self, project: Path, db: Path, log, cancel):
        self.project = project
        self.db = db
        self.log = log
        self.cancel = cancel
        self.colmap, self.env = tool_env("colmap", tool_path("colmap"))
        self.work = project / "colmap" / "posecheck"
        meta = json.loads((project / "colmap" / "views.json").read_text())
        # several recordings in one project: each keeps its own camera path, one after the other
        self.group = {f"f{f['index']:05d}": int(f.get("source", 0)) for f in meta.get("frames", [])}
        self.raw_times = {f"f{f['index']:05d}": f.get("time", f["index"]) for f in meta.get("frames", [])}
        self.multi = len(set(self.group.values())) > 1
        self.times = {k: t + GROUP_GAP * self.group[k] for k, t in self.raw_times.items()}
        self.attitude = None
        self.level_att = None   # orientation good enough to level the model, not to judge frames
        self.picked = False
        self.up = None      # "up" in the camera's world, when its orientation is levelled by gravity
        self.removed = {}   # frame key -> reason
        self.replaced = []  # frame keys that moved when placed again
        self.warning = None
        self.step = 0
        self.cloud = None
        self.levelled = False
        self.report = None
        self.dropped = np.zeros((0, 3))
        self.confirmed = []  # placed again at the same position
        self.kept_wrong = {}  # did not fit, kept because removing them would take too many
        self.lean_max = None
        self.att_label = None

    def _colmap(self, *args):
        run_cmd([self.colmap, *args], self.log, self.cancel, env=self.env)

    def _out(self, label):
        self.step += 1
        d = self.work / f"{self.step}_{label}"
        d.mkdir(parents=True)
        return d

    def _delete(self, model: Path, keys, label) -> Path:
        """- a copy of the model without every image of these frames"""
        names = [n for n in read_images_bin(model / "images.bin") if frame_key(n) in set(keys)]
        lst = self.work / f"{label}.txt"
        lst.write_text("\n".join(names) + "\n")
        out = self._out(label)
        self._colmap("image_deleter", "--input_path", model, "--output_path", out, "--image_names_path", lst)
        return out

    def _register(self, model: Path) -> Path | None:
        """- unregistered frames placed against the fixed model; None if COLMAP fails"""
        out = self._out("placed")
        try:
            self._colmap("image_registrator", "--database_path", self.db, "--input_path", model, "--output_path", out,
                         "--Mapper.ba_refine_focal_length", "0", "--Mapper.ba_refine_extra_params", "0",
                         "--Mapper.ba_refine_principal_point", "0", "--Mapper.ba_refine_sensor_from_rig", "0")
        except RuntimeError as e:
            self.log(f"Placing frames again failed: {str(e).splitlines()[0]}")
            return None
        return out if (out / "images.bin").exists() else None

    def _when(self, key):
        if key not in self.raw_times:
            return key
        src = f"recording {self.group[key] + 1}, " if self.multi else ""
        return f"{key} ({src}{self.raw_times[key]:g} s)"

    def pick_attitude(self, model: Path):
        """- the camera's own orientation per frame if the recording has some that fits COLMAP, else None
        - one that fits only loosely (up to LEVEL_FIT_MAX) is kept in level_att, for levelling alone"""
        self.picked = True
        if self.multi:
            self.log("Pose check: the project holds several recordings; their orientation data is not compared "
                     "yet, so each camera path and its points are checked.")
            return None
        label, candidates = load_attitudes(self.project, self.times)
        if not candidates:
            self.log(f"Pose check: {label}; checking the camera path only.")
            return None
        keys, _, _, R = frame_path(model, self.times)
        scored = [(attitude_residuals(R, [c.get(k) for k in keys])[1], c, up) for c, up in candidates]
        fit, best, up = min(scored, key=lambda x: x[0])
        if fit > ATT_FIT_MAX:
            if fit <= LEVEL_FIT_MAX:
                self.level_att, self.up = best, up
                self.log(f"Pose check: the recording's orientation data ({label}) matches COLMAP only to "
                         f"{fit:.1f}° on average: too loose to judge single frames (needs {ATT_FIT_MAX:g}°), "
                         "so it only levels the model; checking the camera path.")
            else:
                self.log(f"Pose check: the recording's orientation data ({label}) does not match COLMAP "
                         f"(off by {fit:.1f}° on average), so it is not used; checking the camera path only.")
            return None
        self.log(f"Pose check: comparing every frame with the camera's own orientation ({label}, "
                 f"matches COLMAP to {fit:.1f}° on average).")
        self.up = up
        self.att_label = f"{label}, matches COLMAP to {fit:.1f}°"
        return best

    def inspect(self, model: Path):
        """- (keys, centres, wrong {key: reason}, off-path keys, breaks) of one model"""
        keys, t, C, R = frame_path(model, self.times)
        # each recording's path on its own: the step from one recording to the next is no break
        outliers, breaks = [], []
        g = np.array([self.group.get(k, 0) for k in keys])
        for grp in dict.fromkeys(g.tolist()):
            idx = np.flatnonzero(g == grp)
            if len(idx) < 3:
                continue
            o, b = find_problems(t[idx], C[idx])
            outliers += [int(idx[i]) for i in o]
            breaks += [int(idx[i]) for i in b]
        wrong = {keys[k]: "jumps off the camera path and back" for k in outliers}
        if self.attitude:
            res, _, _ = attitude_residuals(R, [self.attitude.get(k) for k in keys])
            for k in np.flatnonzero(res > ROT_MAX_DEG):
                wrong.setdefault(keys[k], f"turned {res[k]:.1f}° away from the camera's own orientation")
        support = frame_support(model)
        if support:
            usual = float(np.median([n for n, _ in support.values()]))
            usual_miss = float(np.median([e for _, e in support.values()]))
            for k in keys:
                n, e = support.get(k, (0, 0.0))
                if n < FEW_POINTS * usual:
                    wrong.setdefault(k, f"held by only {n} points ({n / max(usual, 1):.0%} of a normal frame)")
                elif e > max(MISS_PX, 4 * usual_miss):
                    wrong.setdefault(k, f"its points miss it by {e:.1f} px")
        # expected positions from the frames that are not already known to be wrong
        rest = [i for i, k in enumerate(keys) if k not in wrong]
        off = off_path(t[rest], C[rest]) if len(rest) >= 3 else np.zeros(len(rest))
        soft = [keys[rest[j]] for j in np.flatnonzero(off > OFF_PATH)]
        return keys, C, wrong, soft, breaks

    def _allowed(self, order, bad):
        """- removing these frames as single outliers stays within the limits"""
        pos = sorted(order.index(k) for k in bad)
        neighbours = any(b - a == 1 for a, b in zip(pos, pos[1:]))
        return len(bad) <= max(1, int(MAX_OUTLIERS * len(order))) and not neighbours

    def _triangulate(self, model: Path) -> Path:
        """- points again for the final poses (removing frames drops the points only they saw);
          poses stay exactly as they are"""
        out = self._out("points")
        try:
            self._colmap("point_triangulator", "--database_path", self.db, "--image_path", self.project / "images",
                         "--input_path", model, "--output_path", out, "--clear_points", "0",
                         "--refine_intrinsics", "0", "--Mapper.ba_refine_sensor_from_rig", "0",
                         "--Mapper.fix_existing_frames", "1")
        except RuntimeError as e:
            self.log(f"Adding points again failed, keeping the points as they are: {str(e).splitlines()[0]}")
            return model
        return out if (out / "points3D.bin").exists() else model

    def run(self, model: Path) -> Path:
        """- checked model (model itself if nothing changed), points cleaned; writes the report"""
        before = frame_path(model, self.times)
        model = self._check(model)
        model = self._clean(model)
        self.write_report(before, model)
        return model

    def _clean(self, model: Path) -> Path:
        """- points that would start the splat in the wrong place removed (cloud.py)"""
        from . import cloud
        keys, _, C, _ = frame_path(model, self.times)
        if len(keys) < 2:
            return model
        step = float(np.median(np.linalg.norm(np.diff(C, axis=0), axis=1)))
        try:
            out, counts, total, self.dropped = cloud.clean(model, self.work, self._colmap, C, step)
        except RuntimeError as e:
            self.log(f"Point clean-up skipped: {str(e).splitlines()[0]}")
            return model
        self.cloud = {"total": total, "removed": counts}
        n = sum(counts.values())
        if n:
            self.log(f"Point clean-up: removed {n} of {total} points ({n / max(total, 1):.1%}): "
                     + ", ".join(f"{v} {k}" for k, v in counts.items()) + ".")
        else:
            self.log(f"Point clean-up: all {total} points kept.")
        return out

    def _check(self, model: Path) -> Path:
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True)
        keys = frame_path(model, self.times)[0]
        if len(keys) < MIN_CHECK_FRAMES:
            self.log(f"Pose check skipped: {len(keys)} frames are too few to tell a normal step "
                     f"(needs {MIN_CHECK_FRAMES}).")
            return model
        self.attitude = self.pick_attitude(model)
        keys, C, wrong, soft, breaks = self.inspect(model)
        if not wrong and not soft and not breaks:
            self.log(f"Pose check: all {len(keys)} frames fit.")

        # 1) wrong or doubtful frames: place again, remove the ones still wrong
        check = sorted(set(wrong) | set(soft), key=keys.index)
        if check:
            for k in check:
                self.log(f"Pose check: {self._when(k)} "
                         f"{wrong.get(k, 'is far from where its neighbours put it')}; placing it again.")
            before = {k: C[keys.index(k)] for k in check}
            placed = self._register(self._delete(model, check, "check"))
            if placed is None:
                bad = {k: wrong[k] + "; could not be placed again" for k in wrong}
                model = self._remove(model, keys, bad, keep_if_too_many=model)
            else:
                placed = self._triangulate(placed)
                keys2, C2, wrong2, _, _ = self.inspect(placed)
                bad = {k: (wrong2[k] if k in wrong2 else "could not be placed again") + ", also after placing it again"
                       for k in check if k not in keys2 or k in wrong2}
                bad.update({k: r + " (newly placed)" for k, r in wrong2.items() if k not in keys})
                step = float(np.median(np.linalg.norm(np.diff(C, axis=0), axis=1)))
                self.replaced = [k for k in check if k in keys2 and k not in bad
                                 and np.linalg.norm(C2[keys2.index(k)] - before[k]) > 0.1 * step]
                if self.replaced:
                    self.log("Placed again at a new position: " + ", ".join(self._when(k) for k in self.replaced))
                kept = [k for k in check if k in keys2 and k not in bad and k not in self.replaced]
                self.confirmed = kept
                if kept:
                    self.log("Placed again at the same position, so it fits the model: "
                             + ", ".join(self._when(k) for k in kept))
                model = self._remove(placed, keys, bad, keep_if_too_many=placed)

        # 1b) blurred frames: placing them again does not make them sharp
        keys = frame_path(model, self.times)[0]
        blur = blurred(keys, frame_sharpness(self.project, set(keys)))
        if blur:
            model = self._remove(model, keys, {k: f"blurred ({v:.0%} as sharp as the frames around it)"
                                               for k, v in blur.items()}, keep_if_too_many=model)

        # 2) breaks: keep the largest part
        keys, _, _, _, breaks = self.inspect(model)
        if breaks:
            ps = parts(len(keys), breaks)
            cut = [keys[i] for p in ps[1:] for i in p]
            where = ", ".join(f"between {keys[i]} and {keys[i + 1]}" for i in breaks)
            if len(cut) > MAX_BREAK_PART * len(keys):
                self._warn(f"The camera path breaks {where}; the parts are {', '.join(str(len(p)) for p in ps)} "
                           "frames long. Nothing was removed because the smaller part is too large. Try more "
                           "frames per second or a shorter time range.")
            else:
                self.log(f"Pose check: the camera path breaks {where}. Keeping the largest part "
                         f"({len(ps[0])} frames), removing {len(cut)}.")
                model = self._delete(model, cut, "break")
                for k in cut:
                    self.removed[k] = "in a smaller part of the model, cut off by a jump in the camera path"

        # 3) bending: needs orientation levelled by gravity (the Osmo 360's)
        if self.attitude and self.up is not None:
            keys, _, _, R = frame_path(model, self.times)
            Q = [self.attitude.get(k) for k in keys]
            _, _, X = attitude_residuals(R, Q)
            tilt = lean(R, Q, X, self.up)
            worst = float(np.nanmax(tilt)) if np.any(~np.isnan(tilt)) else 0.0
            self.lean_max = worst
            bent = [keys[i] for i in np.flatnonzero(tilt > BEND_MAX_DEG)]
            if not bent:
                self.log(f"Pose check: the model is not bent (no stretch leans more than {worst:.1f}° "
                         "against gravity).")
            elif len(bent) > MAX_BREAK_PART * len(keys):
                self._warn(f"The model is bent: {len(bent)} of {len(keys)} frames lean up to {worst:.1f}° away from "
                           "the rest against gravity. Nothing was removed because that is too large a part. "
                           "Try the Incremental mapper, or a shorter time range.")
            else:
                self.log(f"Pose check: the model is bent; {len(bent)} frames lean up to {worst:.1f}° away from the "
                         "rest against gravity. Removing them.")
                model = self._delete(model, bent, "bent")
                for k in bent:
                    i = keys.index(k)
                    self.removed[k] = f"in a stretch of the model that leans {tilt[i]:.1f}° away from the rest (bent)"
        return model

    def _remove(self, model, order, bad, keep_if_too_many):
        """- model without the bad frames, or unchanged with a warning when that would remove too many"""
        if not bad:
            return model
        if not self._allowed(order, bad):
            self._warn(f"{len(bad)} frames do not fit ({', '.join(self._when(k) for k in bad)}). They were kept: "
                       "this many, or neighbouring ones, usually mean the whole model is unreliable.")
            # frames COLMAP could not place again are gone from that model either way: say so
            there = set(frame_path(keep_if_too_many, self.times)[0])
            self.removed.update({k: r for k, r in bad.items() if k not in there})
            self.kept_wrong.update({k: r for k, r in bad.items() if k in there})
            return keep_if_too_many
        self.removed.update(bad)
        self.log("Pose check: removing " + ", ".join(self._when(k) for k in bad))
        return self._delete(model, list(bad), "removed")

    def _warn(self, msg):
        self.warning = (self.warning + " " if self.warning else "") + msg
        self.log("Pose check: " + msg)

    def move_removed(self):
        """- images and masks of removed frames -> images_removed/, with removed_frames.txt"""
        if not self.removed:
            return
        dst = self.project / REMOVED
        for key in self.removed:
            for d in ("images", "masks"):
                for src in (self.project / d).rglob(f"*_{key}.*"):
                    target = dst / src.relative_to(self.project)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(target))
        lines = [f"{self._when(k)}: {r}" for k, r in sorted(self.removed.items())]
        (dst / "removed_frames.txt").write_text(
            "Frames the pose check removed from the model. Their images and masks are in this folder;\n"
            "running COLMAP again puts them back first.\n\n" + "\n".join(lines) + "\n")

    def level(self, model: Path) -> Path:
        """- the model turned so that down is down, when the camera's orientation is levelled by gravity"""
        if not self.picked:
            self.attitude = self.pick_attitude(model)
        att = self.attitude or self.level_att
        if not att or self.up is None:
            self.log("Levelling: the recording has no orientation levelled by gravity; the model keeps "
                     "COLMAP's orientation. Set the floor in the 3D view if it lies askew.")
            return model
        keys, _, _, R = frame_path(model, self.times)
        Q = [att.get(k) for k in keys]
        _, _, X = attitude_residuals(R, Q)
        T, tilt, spread = levelling(R, Q, X, self.up)
        if spread > LEVEL_SPREAD_MAX:
            self.log(f"Levelling skipped: the frames disagree on where up is ({spread:.1f}°, at most "
                     f"{LEVEL_SPREAD_MAX:g}°). Set the floor in the 3D view if the model lies askew.")
            return model
        if np.allclose(T, np.eye(3), atol=1e-6):
            return model
        self.work.mkdir(parents=True, exist_ok=True)
        out = self._out("level")
        tf = self.work / "level.txt"
        tf.write_text("1 " + " ".join(f"{v:.17g}" for v in _quat_of(T)) + " 0 0 0\n")   # scale, quaternion, shift
        self._colmap("model_transformer", "--input_path", model, "--output_path", out, "--transform_path", tf)
        self.log(f"Levelling: model turned so that down is down (gravity from the camera; it was tilted "
                 f"{tilt:.1f}°, frames agree to {spread:.1f}°). Down is +y, the first frame looks along +z.")
        self.levelled = True
        return out

    def write_report(self, before, model: Path):
        """- colmap/posecheck.json: a top view of the camera path and the points, with what the check did
          to every frame, for the app to draw"""
        from .colmap_run import read_points_xyz
        keys0, t0, C0, _ = before
        keys1, _, C1, R1 = frame_path(model, self.times)
        if not len(keys0):
            return
        # top view: "up" from the camera's gravity-levelled orientation, else the flattest axis of the path
        up, source = None, "estimated from the camera path"
        att = self.attitude or self.level_att
        if att and self.up is not None and len(keys1) >= MIN_CHECK_FRAMES:
            Q = [att.get(k) for k in keys1]
            _, _, X = attitude_residuals(R1, Q)
            ups = [R1[i] @ X.T @ Q[i].T @ np.asarray(self.up) for i in range(len(keys1)) if Q[i] is not None]
            if ups:
                up, source = np.mean(ups, axis=0), "gravity, from the camera"
        allc = np.vstack([C0, C1]) if len(C1) else C0
        mid = allc.mean(axis=0)
        _, _, Vt = np.linalg.svd(allc - mid)
        if up is None:
            up = Vt[2]
        up = up / np.linalg.norm(up)
        a = Vt[0] - (Vt[0] @ up) * up
        if np.linalg.norm(a) < 1e-9:
            a = np.cross(up, [1.0, 0, 0])
        a /= np.linalg.norm(a)
        b = np.cross(up, a)
        flat = lambda P: np.round(np.c_[(P - mid) @ a, (P - mid) @ b], 4).tolist()  # noqa: E731
        pos0 = dict(zip(keys0, flat(C0)))
        pos1 = dict(zip(keys1, flat(C1))) if len(C1) else {}
        frames = []
        for k, t in zip(keys0, t0):
            f = {"key": k, "time": float(self.raw_times.get(k, t)), "x": None, "y": None, "status": "ok", "reason": ""}
            if k in self.removed:
                f.update(status="removed", reason=self.removed[k])
                f["x"], f["y"] = pos0[k]
            else:
                f["x"], f["y"] = pos1.get(k, pos0[k])
                if k in self.kept_wrong:
                    f.update(status="doubtful", reason=self.kept_wrong[k] + "; kept")
                elif k in self.replaced:
                    f.update(status="placed", reason="placed again at a new position")
                    f["from"] = pos0[k]
                elif k in self.confirmed:
                    f.update(status="confirmed", reason="checked again, it fits")
            frames.append(f)
        pts = read_points_xyz(model / "points3D.bin")
        rng = np.random.default_rng(0)
        sample = lambda P, n: P[rng.choice(len(P), n, replace=False)] if len(P) > n else P  # noqa: E731
        self.report = {
            "frames": frames,
            "points": flat(sample(pts, 4000)) if len(pts) else [],
            "dropped": flat(sample(self.dropped, 1500)) if len(self.dropped) else [],
            "up": source,
            "orientation": self.att_label,
            "lean_max": self.lean_max,
            "cloud": self.cloud,
            "warning": self.warning,
        }
        (self.project / "colmap" / "posecheck.json").write_text(json.dumps(self.report))

    def summary(self) -> str:
        parts_ = []
        if self.replaced:
            parts_.append(f"{len(self.replaced)} frame(s) placed again")
        if self.removed:
            parts_.append(f"{len(self.removed)} frame(s) removed ({REMOVED}/removed_frames.txt)")
        return "; ".join(parts_)


def restore_removed(project: Path, log=print) -> int:
    """- move images and masks from images_removed/ back; returns how many files"""
    src = project / REMOVED
    if not src.is_dir():
        return 0
    n = 0
    for f in src.rglob("*"):
        if f.is_file() and f.name != "removed_frames.txt":
            target = project / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(target))
            n += 1
    shutil.rmtree(src)
    if n:
        log(f"Put back {n} files from {REMOVED}/ that an earlier pose check had removed.")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the camera poses of a Roundworks project and remove frames "
                                             "that do not fit (writes sparse/0 again).")
    ap.add_argument("project")
    ap.add_argument("--dry-run", action="store_true", help="Only report, change nothing")
    a = ap.parse_args(argv)
    project = Path(a.project)
    model = project / "sparse" / "0"
    db = project / "colmap" / "database.db"
    for p in (model / "images.bin", db, project / "colmap" / "views.json"):
        if not p.exists():
            print(f"Missing {p}: run the COLMAP stage of Roundworks on this project first.", file=sys.stderr)
            return 1
    if (project / REMOVED).exists():
        print(f"{REMOVED}/ exists already: this project was checked before. Run COLMAP again to start over.",
              file=sys.stderr)
        return 1
    check = PoseCheck(project, db, lambda m, verbose=False: None if verbose else print(m), threading.Event())
    if a.dry_run:
        check.attitude = check.pick_attitude(model)
        keys, _, wrong, soft, breaks = check.inspect(model)
        print(f"{len(keys)} frames registered.")
        for k, r in wrong.items():
            print(f"Wrong: {check._when(k)}: {r}")
        print("Far from the expected position (only placed again):", ", ".join(soft) or "none")
        print("Breaks:", ", ".join(f"{keys[i]} | {keys[i + 1]}" for i in breaks) or "none")
        return 0
    result = check.level(check.run(model))
    if result != model:
        tmp = project / "sparse" / "0_checked"
        shutil.copytree(result, tmp)
        shutil.rmtree(model)
        tmp.rename(model)
        check.move_removed()
        try:
            run_cmd([check.colmap, "model_converter", "--input_path", model, "--output_path",
                     project / "points3D.ply", "--output_type", "PLY"], check.log, check.cancel, env=check.env)
        except RuntimeError as e:
            print(f"Skipped PLY export: {e}")
    shutil.rmtree(check.work, ignore_errors=True)
    print(f"Model: {len(read_images_bin(model / 'images.bin'))} images, {count_points(model / 'points3D.bin')} points."
          + (f" {check.summary()}." if check.summary() else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
