"""Lens model, rig and virtual pinhole views.

- axes (OpenCV): x right, y down, z forward
- rig = frame of lens 0 (front); lens 1 = rig turned 180° about y
- lens model (checked on Osmo 360 footage):
  r = theta + k1*theta^2 + k2*theta^3 + k3*theta^4 + k4*theta^5,
  u = fx*r*cos(phi) + cx, v = fy*r*sin(phi) + cy
- not OpenCV's fisheye model (odd powers only): that folds back before 90°,
  but the lenses see about 92°
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import cv2
import numpy as np

R_LENS_FROM_RIG = [np.eye(3), np.diag([-1.0, 1.0, -1.0])]

# Usable image circle as a fraction of half the image width. Scene content was
# measured out to ~1880 of 1920 px on Osmo 360 footage; 0.95 (~1824 px, ~93 deg)
# keeps clear of the soft rim while the two lenses still overlap slightly.
DEFAULT_CIRCLE = 0.95


def scaled_lens(L, s):
    """- lens intrinsics for a frame scaled by s"""
    return dataclasses.replace(L, fx=L.fx * s, fy=L.fy * s, cx=L.cx * s, cy=L.cy * s,
                               width=int(L.width * s), height=int(L.height * s))


def lens_radius(theta, k):
    return theta + k[0] * theta**2 + k[1] * theta**3 + k[2] * theta**4 + k[3] * theta**5


def theta_max(lens, circle=DEFAULT_CIRCLE):
    """- largest angle from the lens axis that is still inside the usable circle"""
    ts = np.linspace(0, np.radians(120), 6000)
    r = lens_radius(ts, lens.k) * lens.fx
    lim = circle * lens.width / 2
    inc = np.concatenate([[True], np.diff(r) > 0])
    ok = (r <= lim) & np.cumprod(inc).astype(bool)
    return float(ts[ok][-1])


def project_lens(dirs_lens, lens, tmax):
    """- directions in the lens frame (..., 3) -> pixel maps u, v and a validity mask"""
    x, y, z = dirs_lens[..., 0], dirs_lens[..., 1], dirs_lens[..., 2]
    th = np.arctan2(np.hypot(x, y), z)
    r = lens_radius(th, lens.k)
    ph = np.arctan2(y, x)
    u = lens.fx * r * np.cos(ph) + lens.cx
    v = lens.fy * r * np.sin(ph) + lens.cy
    return u.astype(np.float32), v.astype(np.float32), th <= tmax


# ---------------------------------------------------------------- rotations
def rot_yaw_pitch(yaw_deg, pitch_deg):
    """- rotation view -> parent for a view at yaw (right +) and pitch (up +)"""
    y, p = np.radians(yaw_deg), np.radians(pitch_deg)
    Ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    # y points down, so looking "up" rotates +z towards -y
    Rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return Ry @ Rx


def quat_wxyz(R):
    """- rotation matrix -> quaternion [w, x, y, z]"""
    q = np.empty(4)
    tr = np.trace(R)
    if tr > 0:
        s = np.sqrt(tr + 1.0) * 2
        q[:] = [0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s]
    else:
        i = int(np.argmax(np.diag(R)))
        if i == 0:
            s = np.sqrt(1 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
            q[:] = [(R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s]
        elif i == 1:
            s = np.sqrt(1 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
            q[:] = [(R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s]
        else:
            s = np.sqrt(1 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
            q[:] = [(R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s]
    if q[0] < 0:
        q = -q
    return (q / np.linalg.norm(q)).tolist()


# ---------------------------------------------------------------- views
@dataclass
class View:
    name: str       # folder name, e.g. "L0_C"
    lens: int
    yaw: float      # relative to the lens axis
    pitch: float
    fov: float      # horizontal = vertical field of view in degrees
    size: int

    @property
    def focal(self):
        return (self.size / 2) / np.tan(np.radians(self.fov) / 2)

    def R_lens_from_view(self):
        return rot_yaw_pitch(self.yaw, self.pitch)

    def R_rig_from_view(self):
        return R_LENS_FROM_RIG[self.lens].T @ self.R_lens_from_view()

    def R_view_from_rig(self):
        return self.R_rig_from_view().T


PRESETS = {
    # 5 views per lens: centre, left, right, up, down. Covers the full horizon.
    "standard": {"fov": 90, "dirs": [
        ("C", 0, 0), ("L", -55, 0), ("R", 55, 0), ("U", 0, 50), ("D", 0, -50)]},
    # 9 views per lens: adds the four diagonals. More overlap, ~2x the images.
    "dense": {"fov": 85, "dirs": [
        ("C", 0, 0), ("L", -55, 0), ("R", 55, 0), ("U", 0, 50), ("D", 0, -50),
        ("UL", -45, 40), ("UR", 45, 40), ("DL", -45, -40), ("DR", 45, -40)]},
    # 3 views per lens along the horizon only. Quick tests.
    "light": {"fov": 95, "dirs": [
        ("C", 0, 0), ("L", -55, 0), ("R", 55, 0)]},
}


LENS_CHOICES = {"both": (0, 1), "front": (0,), "back": (1,)}


def lens_indices(choice):
    """- 'both' | 'front' | 'back' -> lens indices; front = lens 0 (middle of the preview)"""
    return LENS_CHOICES.get(choice or "both", (0, 1))


def make_views(preset="standard", size=1600, lenses=(0, 1)):
    """- the pinhole views of a preset, for the chosen lenses"""
    p = PRESETS[preset]
    return [View(f"L{li}_{n}", li, yaw, pitch, p["fov"], size)
            for li in lenses for (n, yaw, pitch) in p["dirs"]]


def view_from_meta(v: dict) -> View:
    """- View from its entry in views.json"""
    return View(v["name"], v["lens"], v["yaw"], v["pitch"], v["fov"], v["size"])


def view_rays(view: View):
    """- unit ray for every pixel of the view, in the view frame"""
    s = view.size
    f = view.focal
    j, i = np.meshgrid(np.arange(s) + 0.5, np.arange(s) + 0.5)
    d = np.stack([(j - s / 2) / f, (i - s / 2) / f, np.ones_like(j)], -1)
    return d / np.linalg.norm(d, axis=-1, keepdims=True)


def equirect_dirs(W, H):
    """- unit direction (rig frame) of every pixel centre of a W x H equirect image"""
    lon = (np.arange(W) + 0.5) / W * 2 * np.pi - np.pi
    lat = np.pi / 2 - (np.arange(H) + 0.5) / H * np.pi
    LON, LAT = np.meshgrid(lon, lat)
    return np.stack([np.cos(LAT) * np.sin(LON), -np.sin(LAT), np.cos(LAT) * np.cos(LON)], -1)


def dirs_to_equirect(dirs_rig, W, H):
    """- directions (rig frame) -> equirect pixel coordinates"""
    x, y, z = dirs_rig[..., 0], dirs_rig[..., 1], dirs_rig[..., 2]
    lon = np.arctan2(x, z)
    lat = np.arcsin(np.clip(-y, -1, 1))
    u = (lon / (2 * np.pi) + 0.5) * W - 0.5
    v = (0.5 - lat / np.pi) * H - 0.5
    return u.astype(np.float32), v.astype(np.float32)


_GRID_CACHE = {}


def _grid_lookup(size, step):
    """- grid coordinates of every pixel, to upsample a coarse grid with cv2.remap"""
    key = (size, step)
    if key not in _GRID_CACHE:
        idx = (np.arange(size, dtype=np.float32)) / step
        _GRID_CACHE[key] = np.meshgrid(idx, idx)
    return _GRID_CACHE[key]


class ViewMaps:
    """Remap tables and mask for one view.
    - built once per run, then each frame is one cv2.remap per view
    - mask: outside the usable lens circle or painted in the preview = black
    """

    GRID = 4  # lens projection is computed every GRID pixels and interpolated in between

    def __init__(self, view: View, lens, tmax, eq_mask=None, eq_align=None, margin_deg=0.0):
        self.view = view
        s, g = view.size, self.GRID
        # projection is smooth: every 4th pixel + bilinear stays within ~0.03 px;
        # grid includes first and last pixel, so borders are interpolated, not extrapolated
        n = -(-(s - 1) // g) + 1
        c = (np.arange(n) * g + 0.5 - s / 2) / view.focal
        xx, yy = np.meshgrid(c, c)
        d = np.stack([xx, yy, np.ones_like(xx)], -1)
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        uc, vc, okc = project_lens(d @ view.R_lens_from_view().T, lens, tmax)
        gx, gy = _grid_lookup(s, g)
        u = cv2.remap(uc, gx, gy, cv2.INTER_LINEAR)
        v = cv2.remap(vc, gx, gy, cv2.INTER_LINEAR)
        ok = cv2.remap(okc.astype(np.float32), gx, gy, cv2.INTER_LINEAR) > 0.5
        # offset into the side-by-side frame (lens 1 sits right of lens 0)
        u = u + view.lens * lens.width
        self.map1, self.map2 = cv2.convertMaps(u, v, cv2.CV_16SC2)
        valid = ok.astype(np.uint8) * 255
        eu = ev = None

        def painted(eq):
            nonlocal eu, ev
            if eu is None:
                d_rig = view_rays(view) @ view.R_rig_from_view().T
                eu, ev = dirs_to_equirect(d_rig, eq.shape[1], eq.shape[0])
            return cv2.remap(eq, eu, ev, cv2.INTER_NEAREST, borderMode=cv2.BORDER_WRAP)

        # mask for training: the painted mask, eroded a little so nothing sits on its edge
        m = valid if eq_mask is None else np.minimum(valid, painted(eq_mask))
        self.mask = cv2.erode(m, np.ones((5, 5), np.uint8))
        self.keep_fraction = float((self.mask > 0).mean())
        # mask for COLMAP: also what is masked for COLMAP only, and the painted area grown by
        # margin_deg (measured in this view, so it is the same angle everywhere; the lens rim is not grown)
        if eq_align is None and (eq_mask is None or margin_deg <= 0):
            self.align_mask = self.mask
        else:
            a = painted(eq_align if eq_align is not None else eq_mask)
            self.align_mask = cv2.erode(np.minimum(valid, grow_masked(a, margin_px(view.focal, margin_deg))),
                                        np.ones((5, 5), np.uint8))
        self.align_keep_fraction = float((self.align_mask > 0).mean())

    def render(self, frame_bgr, table=None):
        """- side-by-side frame -> this view, brightness table applied, masked area black"""
        img = cv2.remap(frame_bgr, self.map1, self.map2, cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_CONSTANT)
        if table is not None:
            img = cv2.LUT(img, table)  # brightness correction; before masking so masked stays black
        img[self.mask == 0] = 0
        return img


def margin_px(focal, deg):
    """- pixels a margin of deg degrees spans at the centre of a view with this focal length"""
    return int(round(focal * np.tan(np.radians(max(0.0, deg))))) if deg > 0 else 0


def grow_masked(keep, r):
    """- keep mask (255 = keep) with the masked area grown by r pixels (a disc)"""
    if r <= 0:
        return keep
    return cv2.erode(keep, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)),
                     borderType=cv2.BORDER_REPLICATE)


def grow_masked_eq(keep, deg):
    """- equirect keep mask with the masked area grown by about deg degrees (exact at the horizon,
      narrower sideways towards the poles; for estimates, the views use the exact margin)"""
    if keep is None or deg <= 0:
        return keep
    return grow_masked(keep, int(round(deg * keep.shape[1] / 360)))


def combine_masks(*masks):
    """- keep masks (255 = keep) combined: kept only where every one keeps; None when all are None"""
    ms = [m for m in masks if m is not None]
    if not ms:
        return None
    out = ms[0]
    for m in ms[1:]:
        out = np.minimum(out, m)
    return out


_preview_maps: dict = {}


def _equirect_maps(lenses, W, H, circle):
    """- one remap table: side-by-side frame -> stitched preview
    - cached per lens set and size"""
    key = (tuple((L.width, L.height, L.fx, L.fy, L.cx, L.cy, tuple(L.k)) for L in lenses), W, H, circle)
    hit = _preview_maps.get(key)
    if hit is not None:
        return hit
    d = equirect_dirs(W, H)
    mu = np.full((H, W), -1, np.float32)  # -1: outside both lenses, remap fills it black
    mv = np.full((H, W), -1, np.float32)
    front = d[..., 2] >= 0
    for li, lens in enumerate(lenses):
        u, v, ok = project_lens(d @ R_LENS_FROM_RIG[li].T, lens, theta_max(lens, circle))
        sel = (front if li == 0 else ~front) & ok
        mu[sel] = u[sel] + li * lens.width
        mv[sel] = v[sel]
    maps = cv2.convertMaps(mu, mv, cv2.CV_16SC2)
    if len(_preview_maps) > 8:
        _preview_maps.clear()
    _preview_maps[key] = maps
    return maps


def equirect_preview(frame_bgr, lenses, W=2048, H=1024, circle=DEFAULT_CIRCLE):
    """- stitched 360° preview from the side-by-side frame; seam at 90°"""
    m1, m2 = _equirect_maps(lenses, W, H, circle)
    return cv2.remap(frame_bgr, m1, m2, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def fit_box(w, h, W=2048, H=1024):
    """- (x0, y0, bw, bh) of a w x h video, centred and as large as fits, in the W x H preview"""
    s = min(W / w, H / h)
    bw, bh = max(2, int(round(w * s))), max(2, int(round(h * s)))
    return (W - bw) // 2, (H - bh) // 2, bw, bh


def letterbox(img, W=2048, H=1024):
    """- plain video frame in the 2:1 preview with black bars, so masks and overlays keep working"""
    x0, y0, bw, bh = fit_box(img.shape[1], img.shape[0], W, H)
    out = np.zeros((H, W, 3), np.uint8)
    out[y0:y0 + bh, x0:x0 + bw] = img if img.shape[:2] == (bh, bw) else cv2.resize(img, (bw, bh), interpolation=cv2.INTER_AREA)
    return out


def view_outlines(views, W=2048, H=1024, steps=48):
    """- border of each view as a polyline in equirect pixels, for the UI overlay"""
    out = []
    t = np.linspace(0, 1, steps, endpoint=False)
    for v in views:
        s = v.size
        f = v.focal
        z, one = np.zeros(steps), np.ones(steps)
        # top, right, bottom, left edge, clockwise
        e = np.concatenate([np.stack([t * s, z], 1), np.stack([one * s, t * s], 1),
                            np.stack([(1 - t) * s, one * s], 1), np.stack([z, (1 - t) * s], 1)])
        d = np.stack([(e[:, 0] - s / 2) / f, (e[:, 1] - s / 2) / f, np.ones(len(e))], -1)
        d = d / np.linalg.norm(d, axis=-1, keepdims=True)
        u, vv = dirs_to_equirect(d @ v.R_rig_from_view().T, W, H)
        out.append({"name": v.name, "lens": v.lens,
                    "points": np.round(np.stack([u, vv], -1), 1).tolist()})
    return out
