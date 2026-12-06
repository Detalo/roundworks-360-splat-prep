"""A mask suggestion for what moves with the camera: the person filming, the selfie stick, a mount.

- those stay put while the surroundings pass by; over many frames of a walk their outline looks the
  same in every frame, the background never does
- held on a stick, the camera tilts and turns a little against your body with every step. With
  the camera's own orientation (Osmo 360), every frame is first turned into a "walking" view:
  level, facing the smoothed walking direction. You stay put in that view even when the camera
  wobbles. The mask found there is turned back into every frame and joined, so it covers you in
  all of them
- per pixel: the local correlation of each frame with the median frame (9x9 window), median over
  the frames; ~1 where the picture keeps its pattern. Plain areas (sky, dark clothes) say nothing
- below the horizon of the walking view: filled from the bottom up to the highest steady outline
  in each column, then widened by about 2°
- needs a recording where the camera moves: standing still, everything stays put
"""
from __future__ import annotations

import numpy as np
import cv2

from . import geometry as g
from .extract import grab_frame

# the Osmo 360's motion sensor axes -> lens 0 / rig axes (measured against COLMAP, ~0.2°)
BODY_TO_RIG = np.array([[0.0, 0.0, -1.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
HEADING_SMOOTH = 2.0     # seconds: the walking direction, without the wobble of single steps


def _dirs(w, h):
    """- unit direction of every equirect pixel (rig convention of dirs_to_equirect)"""
    lon = ((np.arange(w) + 0.5) / w - 0.5) * 2 * np.pi
    lat = (0.5 - (np.arange(h) + 0.5) / h) * np.pi
    lo, la = np.meshgrid(lon, lat)
    return np.stack([np.cos(la) * np.sin(lo), -np.sin(la), np.cos(la) * np.cos(lo)], -1)


def _turn(img, R, interp=cv2.INTER_LINEAR):
    """- equirect image turned by R: output direction d shows the input at R @ d"""
    h, w = img.shape[:2]
    u, v = g.dirs_to_equirect(_dirs(w, h) @ R.T, w, h)
    return cv2.remap(img, u, v, interp, borderMode=cv2.BORDER_WRAP)


def walking_turns(info, times):
    """- per time: rotation walking view -> rig (level, smoothed heading), or None without motion data"""
    if "Osmo 360" not in (info.device or ""):
        return None
    from .motion import read_attitudes
    found = read_attitudes(info.path, info.fps)
    if not found or found[0].up is None:
        return None
    att = found[0]
    up = np.asarray(att.up, float)
    up /= np.linalg.norm(up)
    e1 = np.cross(up, [1.0, 0, 0]) if abs(up[0]) < 0.9 else np.cross(up, [0, 1.0, 0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(up, e1)
    t = np.asarray(att.t, float)
    fwd = np.array([R @ BODY_TO_RIG @ [0, 0, 1.0] for R in att.R])
    psi = np.unwrap(np.arctan2(fwd @ e2, fwd @ e1))
    out = []
    for x in times:
        near = np.abs(t - x) <= HEADING_SMOOTH / 2
        i = int(np.argmin(np.abs(t - x)))
        if not near.any() or abs(t[i] - x) > 0.1:
            return None
        ps = float(psi[near].mean())
        z = np.cos(ps) * e1 + np.sin(ps) * e2
        y = -up
        H = np.stack([np.cross(y, z), y, z], 1)          # walking view -> world
        R_wr = att.R[i] @ BODY_TO_RIG                     # rig -> world
        out.append(R_wr.T @ H)                            # walking view -> rig
    return out

W, H = 512, 256          # work size; the mask is scaled up to the preview afterwards
FRAMES = 32
STEADY = 0.4             # local correlation above this: the pattern stays put
PLAIN = 0.015            # local contrast below this: nothing to tell
MIN_PART = 0.0015        # a steady patch smaller than this share of the picture is noise


def _times(info, start, end):
    kf = [t for t in info.keyframes if start <= t <= end] or list(np.linspace(start, end, FRAMES))
    if len(kf) < 12:   # a short range: take the whole recording, the mask is the same for every frame anyway
        kf = [t for t in info.keyframes if 0.5 <= t <= info.duration - 0.5]
    return [kf[int(i)] for i in np.linspace(0, len(kf) - 1, min(FRAMES, len(kf)))]


def _frames(info, times, turns=None, progress=None):
    s = 0.125
    w, h = int(info.lenses[0].width * s) * 2, int(info.lenses[0].height * s)
    lenses = [g.scaled_lens(L, s) for L in info.lenses]
    out = []
    for i, t in enumerate(times):
        eq = g.equirect_preview(grab_frame(info, t, None, scale=(w, h)), lenses, W, H)
        if turns is not None:
            eq = _turn(eq, turns[i])
        out.append(cv2.cvtColor(eq, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255)
        if progress:
            progress(i + 1, len(times))
    return np.stack(out)


def steadiness(F):
    """- per pixel: how much the local pattern stays the same over the frames (0..1)"""
    M = np.median(F, 0)
    k = (9, 9)

    def stats(a):
        m = cv2.blur(a, k)
        return m, np.maximum(cv2.blur(a * a, k) - m * m, 0)
    mM, vM = stats(M)
    ncc = []
    for f in F:
        mf, vf = stats(f)
        ncc.append((cv2.blur(f * M, k) - mf * mM) / np.sqrt(vf * vM + 1e-6))
    score = np.median(np.stack(ncc), 0)
    score[np.sqrt(vM) < PLAIN] = 0
    return score


def mask_from(score, walking=False):
    """- steadiness -> mask (1 = ignore) at work size
    - walking: the frames were turned into the level walking view, so the horizon is level and
      the lens seams move (no seam filter); otherwise the camera's own view"""
    h, w = score.shape
    lat = 90 - (np.arange(h) + 0.5) / h * 180
    steady = score > STEADY
    if not walking:
        # the seams between the lenses in the preview are steady all the way up: leave them out
        seam = steady[lat > 10].mean(0) > 0.25
        steady[:, cv2.dilate(seam.astype(np.uint8)[None], np.ones((1, 7), np.uint8))[0] > 0] = False
    steady[lat > (5 if walking else -8)] = False
    steady = cv2.morphologyEx(steady.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(steady, 8)
    keep = np.zeros_like(steady)
    low = h * (90 + 20) / 180          # a part counts when it reaches 20° below the horizon
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] >= MIN_PART * h * w and st[i, cv2.CC_STAT_TOP] + st[i, cv2.CC_STAT_HEIGHT] >= low:
            keep[lab == i] = 1
    top = np.full(w, h)
    ys, xs = np.nonzero(keep)
    np.minimum.at(top, xs, ys)
    mask = (np.arange(h)[:, None] >= top[None, :]).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, 15), np.uint8))
    return cv2.dilate(mask, np.ones((5, 5), np.uint8))


def suggest(info, start, end, out_w, out_h, progress=None):
    """- (mask at out_w x out_h as uint8 0/255, share of the sphere it covers)
    - raises ValueError when the camera hardly moved"""
    times = _times(info, start, end)
    turns = walking_turns(info, times)
    F = _frames(info, times, turns, progress)
    F /= F.reshape(len(F), -1).mean(1)[:, None, None]   # exposure changes during the walk
    score = steadiness(F)
    above = score[: H // 2]
    if (above > STEADY).mean() > 0.25:
        raise ValueError("The camera hardly moves in this recording, so everything stays put and nothing "
                         "can be told apart. Paint the mask by hand.")
    m = mask_from(score, walking=turns is not None)
    if turns is not None:
        # back into the camera's view of every frame, joined: you are covered in all of them
        env = np.zeros_like(m)
        for R in turns:
            env |= _turn(m, R.T, cv2.INTER_NEAREST)
        m = cv2.morphologyEx(env, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    big = cv2.resize(m * 255, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
    big = np.where(cv2.GaussianBlur(big, (0, 0), 2) > 127, 255, 0).astype(np.uint8)
    lat = np.cos(((np.arange(out_h) + 0.5) / out_h - 0.5) * np.pi)
    share = float(((big > 0) * lat[:, None]).sum() / (lat.sum() * out_w))
    return big, share
