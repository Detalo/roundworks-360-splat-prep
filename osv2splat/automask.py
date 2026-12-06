"""A mask suggestion for what moves with the camera: the person filming, the selfie stick, a mount.

- those stay put in the picture while the surroundings pass by; over many frames of a walk,
  their outline looks the same in every frame, the background never does
- per pixel: the local correlation of each frame with the median frame (9x9 window), median over
  the frames; ~1 where the picture keeps its pattern. Plain areas (sky, dark hair) say nothing
- only below the horizon (that is where you and the stick are); filled from the bottom up to the
  highest steady outline in each column, then widened by about 2°
- needs a recording where the camera moves: standing still, everything stays put
"""
from __future__ import annotations

import numpy as np
import cv2

from . import geometry as g
from .extract import grab_frame

W, H = 512, 256          # work size; the mask is scaled up to the preview afterwards
FRAMES = 32
STEADY = 0.5             # local correlation above this: the pattern stays put
PLAIN = 0.015            # local contrast below this: nothing to tell
MIN_PART = 0.0015        # a steady patch smaller than this share of the picture is noise


def _times(info, start, end):
    kf = [t for t in info.keyframes if start <= t <= end] or list(np.linspace(start, end, FRAMES))
    if len(kf) < 12:   # a short range: take the whole recording, the mask is the same for every frame anyway
        kf = [t for t in info.keyframes if 0.5 <= t <= info.duration - 0.5]
    return [kf[int(i)] for i in np.linspace(0, len(kf) - 1, min(FRAMES, len(kf)))]


def _frames(info, times, progress=None):
    s = 0.125
    w, h = int(info.lenses[0].width * s) * 2, int(info.lenses[0].height * s)
    lenses = [g.scaled_lens(L, s) for L in info.lenses]
    out = []
    for i, t in enumerate(times):
        eq = g.equirect_preview(grab_frame(info, t, None, scale=(w, h)), lenses, W, H)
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


def mask_from(score):
    """- steadiness -> mask (1 = ignore) at work size"""
    h, w = score.shape
    lat = 90 - (np.arange(h) + 0.5) / h * 180
    steady = score > STEADY
    # the seams between the lenses in the preview are steady all the way up: leave them out
    seam = steady[lat > 10].mean(0) > 0.25
    steady[:, cv2.dilate(seam.astype(np.uint8)[None], np.ones((1, 7), np.uint8))[0] > 0] = False
    steady[lat > -8] = False
    steady = cv2.morphologyEx(steady.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(steady, 8)
    keep = np.zeros_like(steady)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] >= MIN_PART * h * w:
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
    F = _frames(info, _times(info, start, end), progress)
    F /= F.reshape(len(F), -1).mean(1)[:, None, None]   # exposure changes during the walk
    score = steadiness(F)
    above = score[: H // 2]
    if (above > STEADY).mean() > 0.25:
        raise ValueError("The camera hardly moves in this recording, so everything stays put and nothing "
                         "can be told apart. Paint the mask by hand.")
    m = mask_from(score)
    big = cv2.resize(m * 255, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
    big = np.where(cv2.GaussianBlur(big, (0, 0), 2) > 127, 255, 0).astype(np.uint8)
    lat = np.cos(((np.arange(out_h) + 0.5) / out_h - 0.5) * np.pi)
    share = float(((big > 0) * lat[:, None]).sum() / (lat.sum() * out_w))
    return big, share
