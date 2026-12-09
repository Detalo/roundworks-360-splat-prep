"""Camera orientation the camera recorded itself, from whatever the file carries.

Tried in this order, the first one with data wins:
- DJI "djmd" track: attitude quaternion per video frame (field 3.2.9, fused from gyro and
  accelerometer). Osmo 360: checked against COLMAP to ~0.4°. Other DJI cameras use the same
  field number for other things (the O4 Air Unit stores an integer there), so only unit
  quaternions count.
- GoPro "gpmd" track (GPMF): CORI, the camera orientation per frame (HERO8 and later);
  otherwise GYRO, integrated
- Google "camm" track (Camera Motion Metadata, some phones and 360 cameras): orientation
  (type 0), otherwise gyro (type 2), integrated

Only the DJI source is tested on real recordings; GoPro and CAMM follow their published formats.
Whatever the source, the pose check lines it up with COLMAP first and drops it when it does
not fit, so data read the wrong way only switches the orientation check off.
"""
from __future__ import annotations

import functools
import json
import math
import struct
import subprocess
from dataclasses import dataclass

import numpy as np

from .tools import tool_path


@dataclass
class Attitude:
    """- the camera's orientation over time: rotation matrices R[i] at times t[i] (seconds)"""
    source: str
    t: np.ndarray
    R: list
    up: tuple | None = None   # "up" in the camera's world when it is levelled by gravity, else None
    accel: np.ndarray | None = None   # accelerometer magnitude in g at the same times, if recorded

    def at(self, times):
        """- orientation at each of these times (nearest sample), None outside the recording"""
        out = []
        for x in times:
            i = int(np.searchsorted(self.t, x))
            cand = [j for j in (i - 1, i) if 0 <= j < len(self.t)]
            j = min(cand, key=lambda j: abs(self.t[j] - x)) if cand else None
            ok = j is not None and abs(self.t[j] - x) <= 0.1
            out.append(self.R[j] if ok else None)
        return out


def quat_matrix(q):
    """- unit quaternion [w, x, y, z] -> rotation matrix"""
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def axis_angle_matrix(v):
    """- rotation vector (axis × angle in radians) -> rotation matrix"""
    a = float(np.linalg.norm(v))
    if a < 1e-12:
        return np.eye(3)
    k = np.asarray(v, float) / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def turn_blur(att: Attitude, times, shutter, focal, fps):
    """- motion blur in pixels that the camera's turning causes at these times: turn rate x shutter x
      focal length (rate over one frame either side); nan where orientation or shutter is missing
    - only turning: moving forward blurs far less at the distances splats are made of"""
    out = np.full(len(times), np.nan)
    for k, (t, s) in enumerate(zip(times, shutter)):
        a, b = att.at([t - 1 / fps, t + 1 / fps])
        if a is not None and b is not None and s > 0:
            angle = math.acos(min(1.0, max(-1.0, (float(np.trace(a.T @ b)) - 1) / 2)))
            out[k] = angle * fps / 2 * s * focal
    return out


def integrate_gyro(t, w, sign=1.0):
    """- orientation from angular rate samples (rad/s), starting at the identity; drifts slowly,
      which the pose check absorbs by lining up each frame only with its neighbours"""
    R = [np.eye(3)]
    for i in range(1, len(t)):
        R.append(R[-1] @ axis_angle_matrix(sign * np.asarray(w[i - 1]) * (t[i] - t[i - 1])))
    return R


# ---------------------------------------------------------------- reading tracks
def _streams(path):
    res = subprocess.run([tool_path("ffprobe"), "-v", "error", "-show_streams", "-of", "json", path],
                         capture_output=True, text=True)
    return json.loads(res.stdout).get("streams", []) if res.returncode == 0 else []


def _packets(path, stream):
    """- (time in seconds, bytes) of every packet of one data track"""
    info = subprocess.run(
        [tool_path("ffprobe"), "-v", "error", "-select_streams", str(stream), "-show_entries",
         "packet=pts_time,duration_time,size", "-of", "csv=p=0", path], capture_output=True, text=True)
    data = subprocess.run(
        [tool_path("ffmpeg"), "-v", "error", "-i", path, "-map", f"0:{stream}", "-c", "copy", "-f", "data", "-"],
        capture_output=True)
    if info.returncode or data.returncode:
        return []
    out, o = [], 0
    for line in info.stdout.split():
        parts = line.split(",")
        try:
            t = float(parts[0])
            dur = float(parts[1]) if parts[1] not in ("", "N/A") else 0.0
            size = int(parts[2])
        except (ValueError, IndexError):
            continue
        out.append((t, dur, data.stdout[o:o + size]))
        o += size
    return out


def _djmd(path, stream, fps):
    from .osv import _fields, _sub
    t, R, acc = [], [], []
    for i, (pt, _dur, pkt) in enumerate(_packets(path, stream)):
        q = a = None
        for f, wt, v in _sub(_sub(_fields(pkt), 3), 2) or []:
            if wt != 2 or f not in (9, 10):
                continue
            comp = {n: val for n, w2, val in _fields(v) or [] if w2 == 5}
            if f == 9 and comp:
                q = [comp.get(k, 0.0) for k in (1, 2, 3, 4)]
            elif f == 10 and comp:
                a = float(np.linalg.norm([comp.get(k, 0.0) for k in (2, 3, 4)]))   # accelerometer, in g
        if q and abs(np.linalg.norm(q) - 1) < 0.02:   # only real unit quaternions
            t.append(pt if pt == pt else i / fps)
            R.append(quat_matrix(q))
            acc.append(a if a is not None else np.nan)
    acc = np.array(acc, float)
    # an accelerometer at rest reads 1 g; anything else means the field holds something else here
    if not len(acc) or np.isnan(acc).mean() > 0.1 or not 0.7 < float(np.nanmedian(acc)) < 1.4:
        acc = None
    # the camera's world is levelled, z pointing down: on the Osmo 360 the accelerometer's reading at
    # rest (which points up, against gravity) lies along -z within 1.5°, and with "up" = -z the front
    # view's image "down" and the ground under the cameras come out below (checked on a walk)
    return [Attitude("DJI camera attitude", np.array(t), R, (0.0, 0.0, -1.0), acc)] if len(t) > 1 else []


def gpmf_items(buf: bytes):
    """- GPMF key-length-value items of one level: [(key, type, struct size, repeat, payload)]"""
    out, i = [], 0
    while i + 8 <= len(buf):
        key = buf[i:i + 4].decode("latin-1")
        typ = chr(buf[i + 4]) if buf[i + 4] else "\0"
        size, rep = buf[i + 5], struct.unpack(">H", buf[i + 6:i + 8])[0]
        n = size * rep
        out.append((key, typ, size, rep, buf[i + 8:i + 8 + n]))
        i += 8 + ((n + 3) & ~3)
    return out


def gpmf_streams(packet: bytes):
    """- {stream key: (values array, scale)} for the CORI and GYRO streams of one GPMF packet"""
    found = {}

    def walk(buf):
        scal = None
        for key, typ, size, rep, data in gpmf_items(buf):
            if typ == "\0":
                walk(data)
            elif key == "SCAL":
                fmt = {"s": "h", "S": "H", "l": "i", "L": "I", "f": "f"}.get(typ)
                if fmt:
                    scal = np.array(struct.unpack(">" + fmt * (len(data) // struct.calcsize(fmt)), data), float)
            elif key in ("CORI", "GYRO") and typ in ("s", "f"):
                fmt = "h" if typ == "s" else "f"
                k = size // struct.calcsize(fmt)
                vals = np.array(struct.unpack(">" + fmt * (k * rep), data), float).reshape(rep, k)
                found[key] = (vals, scal)
    walk(packet)
    return found


def _gpmd(path, stream):
    cori_t, cori, gyro_t, gyro = [], [], [], []
    for pt, dur, pkt in _packets(path, stream):
        for key, (vals, scal) in gpmf_streams(pkt).items():
            s = scal if scal is not None else np.ones(1)
            vals = vals / (s if s.size in (1, vals.shape[1]) else s[0])
            times = pt + (np.arange(len(vals)) + 0.5) * ((dur or 1.0) / len(vals))
            if key == "CORI" and vals.shape[1] == 4:
                cori_t += list(times)
                cori += [quat_matrix(q) for q in vals]
            elif key == "GYRO" and vals.shape[1] == 3:
                gyro_t += list(times)
                gyro += list(vals)
    if len(cori) > 1:
        return [Attitude("GoPro camera orientation (CORI)", np.array(cori_t), cori)]
    if len(gyro) > 1:
        t = np.array(gyro_t)
        return [Attitude("GoPro gyro", t, integrate_gyro(t, gyro, s)) for s in (1.0, -1.0)]
    return []


def _camm(path, stream):
    ori_t, ori, gyro_t, gyro = [], [], [], []
    for pt, _dur, pkt in _packets(path, stream):
        if len(pkt) < 16:
            continue
        kind = struct.unpack("<H", pkt[2:4])[0]
        v = struct.unpack("<3f", pkt[4:16])
        if kind == 0:
            ori_t.append(pt)
            ori.append(axis_angle_matrix(v))
        elif kind == 2:
            gyro_t.append(pt)
            gyro.append(v)
    if len(ori) > 1:
        return [Attitude("camera orientation (CAMM)", np.array(ori_t), ori)]
    if len(gyro) > 1:
        t = np.array(gyro_t)
        return [Attitude("gyro (CAMM)", t, integrate_gyro(t, gyro, s)) for s in (1.0, -1.0)]
    return []


WALKING_G = 0.08   # accelerometer jitter while walking: 0.15-0.3 g; standing, even while turning: under 0.05 g


def movement_plan(att: Attitude, start, end, walk_step, turn_step, min_gap):
    """Times to take frames at, from how the camera moved.
    - while walking: one frame per walk_step seconds of walking
    - standing still: none (the same spot again adds nothing), unless the camera turns
    - turning: one frame per turn_step degrees, so neighbouring frames still overlap
    - never closer than min_gap seconds
    - without accelerometer data every moment counts as walking"""
    t = att.t
    sel = np.flatnonzero((t >= start) & (t < end))
    if not len(sel):
        return []
    walking = _walking(att)
    out = [float(t[sel[0]])]
    last, prev, walked = sel[0], sel[0], 0.0
    for i in sel[1:]:
        if walking[i]:
            walked += t[i] - t[prev]
        prev = i
        turned = np.degrees(np.arccos(np.clip((np.trace(att.R[i] @ att.R[last].T) - 1) / 2, -1, 1)))
        if t[i] - t[last] >= min_gap and (walked >= walk_step or turned >= turn_step):
            out.append(float(t[i]))
            last, walked = i, 0.0
    return out


def _walking(att: Attitude):
    """- per sample: is the person filming walking (accelerometer shaking), True everywhere without data"""
    t = att.t
    if att.accel is None:
        return np.ones(len(t), bool)
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.02
    half = max(1, int(round(0.25 / max(dt, 1e-3))))
    mag = att.accel
    return np.array([np.nanstd(mag[max(0, i - half):i + half + 1]) > WALKING_G for i in range(len(t))])


def drop_still(att: Attitude, times, turn_step):
    """Leave out the moments taken while standing still.
    - times: the frames a fixed rate would take (keyframes); returns the ones to keep
    - a moment stays if, since the last kept one, the camera walked for at least half the usual
      gap, or turned turn_step degrees; the first one always stays"""
    if att.accel is None or len(times) < 2:
        return list(times)
    walking = _walking(att)
    gap = float(np.median(np.diff(times)))
    def idx(x):
        return int(np.clip(np.searchsorted(att.t, x), 0, len(att.t) - 1))
    keep = [times[0]]
    for x in times[1:]:
        a, b = idx(keep[-1]), idx(x)
        seg = slice(a, b + 1)
        walked = float(np.sum(np.diff(att.t[seg]) * walking[a + 1:b + 1])) if b > a else 0.0
        turned = np.degrees(np.arccos(np.clip((np.trace(att.R[b] @ att.R[a].T) - 1) / 2, -1, 1)))
        if walked >= 0.5 * gap or turned >= turn_step:
            keep.append(x)
    return keep


def turn_fill(att: Attitude, times, turn_step, min_gap=0.2):
    """Moments to add between frames where the camera turned more than turn_step degrees.
    - times: the frames already taken (keyframes), in order; returns the extra times only
    - a gap that turned by a is split into ceil(a / turn_step) equal turns, so every view still
      overlaps the same view of the frame before; never closer than min_gap to a neighbour"""
    if len(times) < 2:
        return []
    def idx(x):
        return int(np.clip(np.searchsorted(att.t, x), 0, len(att.t) - 1))
    def angle(i, j):
        return float(np.degrees(np.arccos(np.clip((np.trace(att.R[j] @ att.R[i].T) - 1) / 2, -1, 1))))
    out = []
    for x, y in zip(times, times[1:]):
        a, b = idx(x), idx(y)
        total = angle(a, b)
        n = int(np.ceil(total / turn_step)) - 1
        if n < 1 or b - a < 2:
            continue
        last, part = a, total / (n + 1)
        for i in range(a + 1, b):
            if len([t for t in out if x < t < y]) >= n:
                break
            if angle(last, i) >= part and att.t[i] - att.t[last] >= min_gap and y - att.t[i] >= min_gap:
                out.append(float(att.t[i]))
                last = i
    return out


@functools.lru_cache(maxsize=4)
def _cached(path, mtime, size, fps):
    return tuple(_read(path, fps))


def read_attitudes(path: str, fps: float) -> list:
    """- as _read, cached per file (the app plans frames on every settings change)"""
    import os
    try:
        st = os.stat(path)
    except OSError:
        return []
    return list(_cached(path, st.st_mtime, st.st_size, fps))


def _read(path: str, fps: float) -> list:
    """- every reading of the camera's orientation this file offers (some sources give two
      sign conventions; the pose check keeps the one that fits COLMAP); empty if none"""
    try:
        streams = _streams(path)
        for s in streams:
            tag = s.get("codec_tag_string", "")
            if s.get("codec_type") != "data":
                continue
            if tag == "djmd":
                found = _djmd(path, s["index"], fps)
            elif tag == "gpmd":
                found = _gpmd(path, s["index"])
            elif tag == "camm":
                found = _camm(path, s["index"])
            else:
                continue
            if found:
                return found
    except Exception:  # noqa: BLE001 - unreadable motion data only switches the orientation check off
        return []
    return []
