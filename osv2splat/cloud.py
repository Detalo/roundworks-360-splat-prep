"""Point cloud clean-up before training: drops 3D points that would start the splat in the wrong place.

The trainers start from COLMAP's points. COLMAP already drops the worst (over 4 px, under 1.5°);
this removes what is still doubtful, measured on a 30-frame walk:
- points that miss the images they were seen in by more than 2 px on average (Osmo 360 walk: 9 %)
- points whose rays meet at less than 2°: their depth is unsure
- points far from any other, more than 5x the usual gap for their distance (2.3 %)
- points closer to a camera than a quarter of a step: the person filming, a pole

Camera poses are not touched: the model goes out as text, loses those points, and comes back.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

MAX_ERROR_PX = 2.0
MIN_ANGLE_DEG = 2.0
LONELY = 5.0
NEIGHBOURS = 8
NEAR_CAMERA = 0.25


def _quat(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _lonely(X, centres):
    """- how far each point is from its 8th nearest neighbour, relative to the usual gap at its
      distance from the cameras (far points are sparser, which is fine)"""
    import cv2
    pts = X.astype(np.float32)
    k = min(NEIGHBOURS + 1, len(pts))
    if k < 3:
        return np.zeros(len(pts)), np.full(len(pts), np.inf)
    index = cv2.flann_Index(pts, dict(algorithm=1, trees=4))
    _, d2 = index.knnSearch(pts, k, params={})
    gap = np.sqrt(np.maximum(d2[:, -1], 0))
    depth = np.min(np.linalg.norm(pts[:, None, :] - centres[None, :, :].astype(np.float32), axis=2), axis=1)
    rel = gap / np.maximum(depth, 1e-9)
    return rel / max(float(np.median(rel)), 1e-12), depth


def clean(model: Path, work: Path, colmap, centres, step):
    """- model without doubtful points, written to work/clean
    - returns (path, {reason: count}, total, positions of the removed points)
    - colmap(*args) runs a COLMAP command; centres: camera centres; step: usual distance between frames"""
    txt = work / "cloud_txt"
    txt.mkdir(parents=True, exist_ok=True)
    colmap("model_converter", "--input_path", model, "--output_path", txt, "--output_type", "TXT")

    # image centres, by image id
    lines = (txt / "images.txt").read_text().split("\n")
    head = [ln for ln in lines if ln.startswith("#")]
    # two lines per image; the second (its observations) is empty for an image without points
    body = lines[len(head):]
    if len(body) % 2:
        body = body[:-1]
    centre = {}
    for i in range(0, len(body) - 1, 2):
        f = body[i].split()
        R = _quat([float(v) for v in f[1:5]])
        centre[int(f[0])] = -R.T @ np.array([float(v) for v in f[5:8]])

    # points
    plines = [ln for ln in (txt / "points3D.txt").read_text().split("\n") if ln and not ln.startswith("#")]
    pid, X, err, ang = [], [], [], []
    for ln in plines:
        f = ln.split()
        p = np.array([float(v) for v in f[1:4]])
        ids = {int(v) for v in f[8::2]}
        rays = np.array([centre[i] - p for i in ids if i in centre])
        a = 0.0
        if len(rays) > 1:
            rays /= np.linalg.norm(rays, axis=1)[:, None]
            a = float(np.degrees(np.arccos(np.clip(np.min(rays @ rays.T), -1, 1))))
        pid.append(int(f[0]))
        X.append(p)
        err.append(float(f[7]))
        ang.append(a)
    total = len(pid)
    if total == 0:
        return model, {}, 0, np.zeros((0, 3))
    X, err, ang = np.array(X), np.array(err), np.array(ang)
    lonely, depth = _lonely(X, np.asarray(centres))
    reasons = {
        f"miss their images by more than {MAX_ERROR_PX:g} px": err > MAX_ERROR_PX,
        f"unsure depth (rays meet at under {MIN_ANGLE_DEG:g}°)": ang < MIN_ANGLE_DEG,
        "far from any other point": lonely > LONELY,
        "right next to the camera (the person filming)": depth < NEAR_CAMERA * step,
    }
    drop = np.zeros(total, bool)
    counts = {}
    for label, mask in reasons.items():
        new = mask & ~drop
        if new.any():
            counts[label] = int(new.sum())
        drop |= mask
    if not drop.any():
        return model, {}, total, np.zeros((0, 3))
    gone = {pid[i] for i in np.flatnonzero(drop)}

    keep = [ln for ln, d in zip(plines, drop) if not d]
    (txt / "points3D.txt").write_text("# 3D point list\n" + "\n".join(keep) + "\n")
    for i in range(1, len(body), 2):   # observation lines: X Y POINT3D_ID, ...
        f = body[i].split()
        for j in range(2, len(f), 3):
            if int(f[j]) in gone:
                f[j] = "-1"
        body[i] = " ".join(f)
    (txt / "images.txt").write_text("\n".join(head + body) + "\n")
    out = work / "clean"
    out.mkdir(parents=True, exist_ok=True)
    colmap("model_converter", "--input_path", txt, "--output_path", out, "--output_type", "BIN")
    return out, counts, total, X[drop]
