"""How close a trained splat comes to the photos it never saw.

- with **Measure quality** on, Brush holds back every 8th image and, at the end, renders the splat
  from those cameras into <project>/splat/eval_<step>/
- here each render is compared with its photo, inside the mask: PSNR in dB, higher is closer
  (identical pictures: infinite; 20+ dB looks close; under 15 dB clearly off)
- useful to compare settings on the same recording; the number depends a lot on the scene
"""
from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np

from .tools import imread

EVAL_EVERY = 8
NAME_RE = re.compile(r"^(L\d+_[A-Z]+|cam)_f\d{5}$")


def eval_dir(project: Path) -> Path | None:
    """- the newest eval_<step> folder Brush wrote, or None"""
    best = None
    for d in (Path(project) / "splat").glob("eval_*"):
        m = re.fullmatch(r"eval_(\d+)", d.name)
        if m and d.is_dir() and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), d)
    return best[1] if best else None


def _pair(project: Path, name: str):
    """- (photo, render, valid) for one held-out view, or None"""
    d = eval_dir(project)
    view = name.split("_f")[0]
    rp, pp = (d / f"{name}.png") if d else None, Path(project) / "images" / view / f"{name}.jpg"
    if rp is None or not rp.is_file() or not pp.is_file():
        return None
    render, photo = imread(rp, cv2.IMREAD_COLOR), imread(pp, cv2.IMREAD_COLOR)
    if render is None or photo is None:
        return None
    if render.shape[:2] != photo.shape[:2]:
        render = cv2.resize(render, photo.shape[1::-1], interpolation=cv2.INTER_AREA)
    mp = Path(project) / "images" / "masks" / f"{name}.png"
    m = imread(mp, cv2.IMREAD_GRAYSCALE) if mp.is_file() else None
    valid = (m > 127) if m is not None and m.shape == photo.shape[:2] else np.ones(photo.shape[:2], bool)
    return photo, render, valid


def psnr(a, b, valid) -> float:
    d = (a.astype(np.float32) - b.astype(np.float32))[valid]
    mse = float((d * d).mean()) if d.size else 0.0
    return 99.0 if mse <= 1e-9 else 10 * np.log10(255.0 ** 2 / mse)


def report(project) -> dict | None:
    """- the quality of the newest trained splat, view by view (worst first), or None"""
    project = Path(project).expanduser()
    d = eval_dir(project)
    if d is None:
        return None
    views = []
    for f in sorted(d.glob("*.png")):
        name = f.stem
        if not NAME_RE.match(name):
            continue
        p = _pair(project, name)
        if p:
            views.append({"name": name, "psnr": round(psnr(*p), 2)})
    if not views:
        return None
    views.sort(key=lambda v: v["psnr"])
    lens = {}
    for v in views:
        lens.setdefault(v["name"][:2], []).append(v["psnr"])
    return {"step": int(d.name.split("_")[1]), "count": len(views),
            "mean": round(float(np.mean([v["psnr"] for v in views])), 2),
            "lenses": {k: round(float(np.mean(x)), 2) for k, x in sorted(lens.items())},
            "views": views}


def thumb(project, name: str, kind: str) -> bytes:
    """- a small JPEG of a held-out view's photo or render, masked area dark"""
    if not NAME_RE.match(name) or kind not in ("photo", "render"):
        raise ValueError("unknown view")
    p = _pair(Path(project).expanduser(), name)
    if p is None:
        raise ValueError("no such view")
    img = (p[0] if kind == "photo" else p[1]).copy()
    img[~p[2]] = (img[~p[2]] * 0.25).astype(np.uint8)
    img = cv2.resize(img, (480, int(480 * img.shape[0] / img.shape[1])), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes()
