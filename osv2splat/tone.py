"""Brightness correction: even out exposure over time, match the back lens to the front.

- gains in linear light, applied as a 256-entry table per channel (one cv2.LUT per view)
- flat D-Log M: DJI publishes no D-Log M curve, so DJI's D-Log curve (white paper 2017)
  serves as the approximation:
    linear -> log:  x <= 0.0078: 6.025 x + 0.0929, else 0.256663 log10(0.9892 x + 0.0108) + 0.584555
    log -> linear:  v <= 0.14: (v - 0.0929) / 6.025, else (10^(3.89616 v - 2.27752) - 0.0108) / 0.9892
- finished colours (LUT applied or normal profile): plain 2.4 gamma
"""
from __future__ import annotations

from collections import deque

import cv2
import numpy as np

from . import geometry as g


# ---------------------------------------------------------------- curves
def dlog_to_lin(v):
    v = np.asarray(v, np.float64)
    return np.where(v <= 0.14, (v - 0.0929) / 6.025, (10 ** (3.89616 * v - 2.27752) - 0.0108) / 0.9892)


def lin_to_dlog(x):
    x = np.asarray(x, np.float64)
    safe = np.maximum(x * 0.9892 + 0.0108, 1e-9)
    return np.where(x <= 0.0078, 6.025 * x + 0.0929, np.log10(safe) * 0.256663 + 0.584555)


DLOG_STOP = 0.256663 * np.log10(2)   # D-Log code values per stop on the log part (0.0773)


def curves(lut_applied: bool):
    """- (to linear, from linear) for flat D-Log M or finished colours"""
    if lut_applied:
        return (lambda v: np.power(np.clip(v, 0, 1), 2.4)), (lambda x: np.power(np.clip(x, 0, None), 1 / 2.4))
    return dlog_to_lin, lin_to_dlog


def make_table(gains_bgr, lut_applied):
    """- (1, 256, 3) uint8 table that applies per-channel gains in linear light"""
    to_lin, from_lin = curves(lut_applied)
    v = np.arange(256) / 255.0
    lin = np.maximum(to_lin(v), 0)
    cols = [np.clip(np.round(from_lin(lin * gch) * 255), 0, 255) for gch in gains_bgr]
    return np.stack(cols, -1).astype(np.uint8).reshape(1, 256, 3)


# ---------------------------------------------------------------- lens match
class LensMatcher:
    """Back/front brightness per channel, from the strip both lenses see.
    - works on a 1/8 copy of each frame
    - strip is only a few degrees wide, so estimates are noisy (parallax, flare):
      medians, clipped and masked pixels skipped, running median, limited range
    """

    def __init__(self, info, eq_mask, lut_applied, scale=8, window=7, limit=(0.8, 1.25)):
        self.to_lin, _ = curves(lut_applied)
        self.window = deque(maxlen=window)
        self.limit = limit
        s = 1.0 / scale
        lenses = [g.scaled_lens(L, s) for L in info.lenses]
        W, H = 720, 360
        d = g.equirect_dirs(W, H)
        LAT = -np.arcsin(d[..., 1])
        maps, oks = [], []
        for li, L in enumerate(lenses):
            u, v, ok = g.project_lens(d @ g.R_LENS_FROM_RIG[li].T, L, g.theta_max(info.lenses[li]))
            maps.append((u + li * L.width, v))
            oks.append(ok)
        band = oks[0] & oks[1] & (LAT > np.radians(-40)) & (LAT < np.radians(60))
        if eq_mask is not None:
            m = cv2.resize(eq_mask, (W, H), interpolation=cv2.INTER_NEAREST) > 0
            band &= m
        ys, xs = np.nonzero(band)
        self.ok = len(ys) > 200
        self.map_a = (maps[0][0][ys, xs][None], maps[0][1][ys, xs][None])
        self.map_b = (maps[1][0][ys, xs][None], maps[1][1][ys, xs][None])
        self.size = (lenses[0].width * 2, lenses[0].height)
        self.last = np.ones(3)
        self.start = None   # optional callable: a start value, asked once if the first frame says nothing

    def measure(self, frame_bgr):
        """- back/front ratio per channel (BGR) of one frame, or None if its strip says nothing"""
        small = cv2.resize(frame_bgr, self.size, interpolation=cv2.INTER_AREA)
        a = cv2.remap(small, *self.map_a, cv2.INTER_LINEAR).reshape(-1, 3).astype(np.float64)
        b = cv2.remap(small, *self.map_b, cv2.INTER_LINEAR).reshape(-1, 3).astype(np.float64)
        keep = (a.max(1) < 245) & (b.max(1) < 245) & (a.min(1) > 10) & (b.min(1) > 10)
        if keep.sum() > 100:
            la, lb = self.to_lin(a[keep] / 255.0), self.to_lin(b[keep] / 255.0)
            ok = np.all(la > 1e-4, 1) & np.all(lb > 1e-4, 1)
            la, lb = la[ok], lb[ok]
            # a near object in the strip sits in a different place for each lens (parallax): then the
            # two views do not line up and say nothing about the lenses (correlation 0.1-0.35, ratios
            # of 1.8-2.4); views that line up stay at 0.6-0.9
            if len(la) > 100 and np.corrcoef(np.log(la[:, 1]), np.log(lb[:, 1]))[0, 1] >= 0.5:
                # pixel by pixel, as each pixel is the same direction in both lenses: half the scatter
                # between frames of the ratio of the two medians
                return np.clip(np.median(lb / la, 0), *self.limit)
        return None

    def update(self, frame_bgr):
        """- feed one full-size frame; returns the smoothed back/front ratio per channel (BGR)"""
        if not self.ok:
            return self.last
        r = self.measure(frame_bgr)
        if r is not None:
            self.window.append(r)
        elif not self.window and self.start is not None:
            first, self.start = self.start(), None
            if first is not None:
                self.last = first
        if self.window:
            self.last = np.median(np.array(self.window), 0)
        return self.last


# ---------------------------------------------------------------- exposure
# auto white balance: per mired (1e6 / kelvin) the camera's white moves, the same spot's red/green and
# blue/green move by about 0.017 stops, opposite ways (fitted on 380k pairs of COLMAP observations of
# a D-Log M walk at 161-197 mired; held-out pairs 6+ mired apart came 5-9 % closer in colour)
WB_STOPS_PER_MIRED = 0.017
WB_MAX_MIRED = 40   # fitted range; beyond it the camera may have followed a real change of light


class WhiteBalanceLeveler:
    """Colour gain per frame towards the median white balance of the range; both lenses alike."""

    def __init__(self, kelvin, fps, start, end):
        self.mired = 1e6 / np.where(kelvin > 0, kelvin, np.nan)
        self.fps = fps
        seg = self.mired[int(start * fps):max(int(start * fps) + 1, int(end * fps))]
        seg = seg[np.isfinite(seg)]
        self.ref = float(np.median(seg)) if len(seg) else None
        self.kelvin = (float(1e6 / seg.max()), float(1e6 / seg.min())) if len(seg) else None   # range

    def stops(self, t):
        """- BGR correction in stops at time t: a frame the camera made warmer gets blue back"""
        if self.ref is None:
            return np.zeros(3)
        m = self.mired[min(len(self.mired) - 1, max(0, int(round(t * self.fps))))]
        if not np.isfinite(m):
            return np.zeros(3)
        d = WB_STOPS_PER_MIRED * float(np.clip(m - self.ref, -WB_MAX_MIRED, WB_MAX_MIRED))
        return np.array([-d, 0.0, d])


class ExposureLeveler:
    """Gain per frame and lens towards the median exposure of the range.
    - exposure = ISO x shutter from the OSV metadata
    - half the median exposure -> one stop brighter, and so on
    - limited to max_stops, so 8-bit frames don't clip or crush too far
    """

    def __init__(self, expo, fps, start, end, max_stops=2.0):
        self.expo = expo  # array (N, 2): exposure per frame for lens 0 and 1, or None
        self.fps = fps
        self.max = max_stops
        self.ref = None
        if expo is not None and len(expo):
            i0, i1 = int(start * fps), max(int(start * fps) + 1, int(end * fps))
            seg = expo[i0:i1]
            seg = seg[np.all(seg > 0, 1)]
            if len(seg):
                self.ref = float(np.exp(np.median(np.log(seg))))

    def stops(self, t):
        """- correction in stops for lens 0 and 1 at time t (positive = brighten)"""
        if self.ref is None:
            return np.zeros(2)
        i = min(len(self.expo) - 1, max(0, int(round(t * self.fps))))
        e = self.expo[i]
        if not np.all(e > 0):
            return np.zeros(2)
        return np.clip(np.log2(self.ref / e), -self.max, self.max)

    def spread(self, start, end):
        """- (min, max) exposure in stops relative to the reference over the range"""
        if self.ref is None:  # no usable exposure data in this range
            return 0.0, 0.0
        seg = self.expo[int(start * self.fps):max(int(start * self.fps) + 1, int(end * self.fps))]
        seg = seg[np.all(seg > 0, 1)]
        if not len(seg):
            return 0.0, 0.0
        st = np.log2(seg / self.ref)
        return float(st.min()), float(st.max())
