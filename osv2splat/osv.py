"""Read an Osmo 360 .OSV (or an ordinary video): tracks, lens calibration, camera data.

- an OSV is an MP4: two HEVC fisheye tracks (one per lens), AAC audio,
  "djmd" metadata tracks (one protobuf message per frame), debug tracks, thumbnail
- first djmd message: factory calibration of both lenses (fx, fy, cx, cy, k1..k4)
- every djmd message: ISO, shutter, white balance, IMU samples
- small protobuf reader below, so no extra dependency
"""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import threading
from dataclasses import dataclass, asdict, field

from .tools import tool_path


@dataclass
class Lens:
    index: int            # 0 or 1, matches the video track order
    stream: int           # ffprobe stream index of the video track
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    k: list               # k1..k4, OpenCV fisheye model
    euler_deg: list = field(default_factory=list)   # orientation from metadata, informational


@dataclass
class OsvInfo:
    path: str
    duration: float
    fps: float
    frames: int
    width: int
    height: int
    codec: str
    bit_depth: int
    lenses: list
    device: str = ""
    calibrated: bool = True
    meta_streams: list = field(default_factory=list)  # djmd tracks, one per lens
    keyframes: list = field(default_factory=list)     # keyframe times (s) of the first lens track
    kind: str = "osv"     # "osv" (two fisheye lenses) or "video" (one ordinary camera: phone, action cam)
    colour_profile: str = ""  # "dlog" (D-Log M), "normal", or "" when the file does not say

    def to_dict(self):
        return asdict(self)


# ---------------------------------------------------------------- protobuf
def _varint(b: bytes, i: int):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def _fields(b: bytes):
    """- one protobuf message level -> [(field, wire type, value)], or None if malformed"""
    out = []
    i = 0
    try:
        while i < len(b):
            key, i = _varint(b, i)
            f, t = key >> 3, key & 7
            if f == 0:
                return None
            if t == 0:
                v, i = _varint(b, i)
            elif t == 1:
                v = struct.unpack("<d", b[i:i + 8])[0]
                i += 8
            elif t == 5:
                v = struct.unpack("<f", b[i:i + 4])[0]
                i += 4
            elif t == 2:
                ln, i = _varint(b, i)
                if i + ln > len(b):
                    return None
                v = b[i:i + ln]
                i += ln
            else:
                return None
            out.append((f, t, v))
    except (IndexError, struct.error):
        return None
    return out


def _sub(msg, num):
    for f, t, v in msg or []:
        if f == num and t == 2:
            return _fields(v)
    return None


def parse_calibration(sample: bytes):
    """- lens intrinsics of both lenses from the first djmd message"""
    root = _fields(sample)
    stream_info = _sub(root, 2)
    lens_block = _sub(stream_info, 6)
    lenses = []
    if not lens_block:
        return []
    for f, t, v in lens_block:
        if t != 2:
            continue
        m = _fields(v)
        if not m:
            continue
        vals = {ff: vv for ff, tt, vv in m if tt == 5}
        if not all(n in vals for n in (1, 2, 3, 4, 5, 6, 7, 8)):
            continue
        lenses.append({
            "fx": vals[1], "fy": vals[2], "cx": vals[3], "cy": vals[4],
            "k": [vals[5], vals[6], vals[7], vals[8]],
            "w": vals.get(10), "h": vals.get(11),
            "euler": [vals.get(12, 0.0), vals.get(13, 0.0), vals.get(14, 0.0)],
        })
    return lenses


DLOG_M = 19   # djmd 2.4.1 on the Osmo 360: 19 with D-Log M, field absent with normal colours


def colour_profile(sample: bytes) -> str:
    """- the colour profile the camera recorded with, from the first djmd packet
    - tested on Osmo 360 files: D-Log M has 2.4.1 = 19, normal colours leave 2.4 empty"""
    root = _fields(sample)
    if not root or _sub(root, 2) is None:
        return ""
    vals = [v for f, t, v in _sub(_sub(root, 2), 4) or [] if f == 1 and t == 0]
    if not vals:
        return "normal"
    return "dlog" if vals[0] == DLOG_M else ""   # another value: a profile we have not seen


def _device_name(sample: bytes) -> str:
    root = _fields(sample)
    head = _sub(_sub(root, 1), 1)
    for f, t, v in head or []:
        if f == 10 and t == 2:
            try:
                return v.decode()
            except UnicodeDecodeError:
                pass
    return ""


# ---------------------------------------------------------------- probe
def probe(path: str) -> OsvInfo:
    """- read tracks and calibration with ffprobe/ffmpeg
    - fewer than two large video tracks: treated as an ordinary video"""
    ffprobe = tool_path("ffprobe")
    res = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", path],
        capture_output=True, text=True)
    if res.returncode != 0:
        raise ValueError(f"ffprobe could not read the file: {res.stderr.strip()[:300]}")
    data = json.loads(res.stdout)
    all_vids = [s for s in data["streams"]
                if s.get("codec_type") == "video" and s.get("codec_name") != "mjpeg" and (s.get("width") or 0) >= 320]
    vids = [s for s in all_vids if s["width"] >= 1000]
    if len(vids) < 2:
        if all_vids:
            return _probe_plain(path, data, all_vids[0])
        raise ValueError("No video track found in this file.")
    vids = vids[:2]
    meta_streams = [s["index"] for s in data["streams"]
                    if s.get("codec_type") == "data" and s.get("codec_tag_string") == "djmd"]

    v0 = vids[0]
    num, den = (v0.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    duration = float(data["format"].get("duration") or v0.get("duration") or 0)
    frames = int(v0.get("nb_frames") or round(duration * fps))
    pix = v0.get("pix_fmt", "")
    depth = 10 if "10" in pix else 8

    calib, device, profile = [], "", ""
    if meta_streams:
        sample = _first_data_sample(path, meta_streams[0])
        if sample:
            calib = parse_calibration(sample)
            device = _device_name(sample)
            # only where the field is known to mean the colour profile
            profile = colour_profile(sample) if "Osmo 360" in device else ""

    lenses = []
    calibrated = len(calib) >= 2
    for i, s in enumerate(vids):
        w, h = int(s["width"]), int(s["height"])
        if calibrated:
            c = calib[i]
            lenses.append(Lens(i, s["index"], w, h, c["fx"], c["fy"], c["cx"], c["cy"], c["k"], c["euler"]))
        else:
            # Fallback: equidistant fisheye, ~190 degrees across the image width.
            f = (w / 2) / 1.658
            lenses.append(Lens(i, s["index"], w, h, f, f, w / 2, h / 2, [0, 0, 0, 0], []))

    return OsvInfo(path=path, duration=duration, fps=fps, frames=frames,
                   width=int(v0["width"]), height=int(v0["height"]),
                   codec=v0.get("codec_name", ""), bit_depth=depth,
                   lenses=lenses, device=device, calibrated=calibrated, meta_streams=meta_streams[:2],
                   colour_profile=profile,
                   keyframes=_keyframe_times(path, vids[0]["index"]))


def _probe_plain(path: str, data: dict, v: dict) -> OsvInfo:
    """- ordinary video (phone, action cam): one camera, lens unknown (COLMAP estimates it)"""
    num, den = (v.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    duration = float(data["format"].get("duration") or v.get("duration") or 0)
    w, h = int(v["width"]), int(v["height"])
    # phones store portrait clips as landscape + a rotation; ffmpeg turns the decoded frames upright
    rot = next((sd.get("rotation") for sd in v.get("side_data_list") or [] if "rotation" in sd), 0) or 0
    if round(abs(float(rot))) % 180 == 90:
        w, h = h, w
    f = 0.6 * max(w, h)  # placeholder only; COLMAP solves the real focal length
    return OsvInfo(path=path, duration=duration, fps=fps, frames=int(v.get("nb_frames") or round(duration * fps)),
                   width=w, height=h, codec=v.get("codec_name", ""),
                   bit_depth=10 if "10" in v.get("pix_fmt", "") else 8,
                   lenses=[Lens(0, v["index"], w, h, f, f, w / 2, h / 2, [0, 0, 0, 0], [])],
                   device=(data["format"].get("tags") or {}).get("com.apple.quicktime.model", ""),
                   calibrated=False, keyframes=_keyframe_times(path, v["index"]), kind="video")


def _keyframe_times(path: str, stream_index: int) -> list:
    """- keyframe times; reading packet flags takes a fraction of a second"""
    res = subprocess.run(
        [tool_path("ffprobe"), "-v", "error", "-select_streams", str(stream_index),
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", path], capture_output=True, text=True)
    out = []
    for line in res.stdout.splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                out.append(float(parts[0]))
            except ValueError:
                pass
    return out


def keyframe_interval(info) -> float | None:
    """- median gap between keyframes in seconds, or None"""
    k = info.keyframes
    if len(k) < 2:
        return None
    gaps = sorted(b - a for a, b in zip(k, k[1:]))
    return gaps[len(gaps) // 2]


def _first_data_sample(path: str, stream_index: int) -> bytes | None:
    ffmpeg = tool_path("ffmpeg")
    res = subprocess.run(
        [ffmpeg, "-v", "error", "-i", path, "-map", f"0:{stream_index}", "-c", "copy",
         "-f", "data", "-frames:d", "1", "-"],
        capture_output=True)
    return res.stdout if res.returncode == 0 and res.stdout else None


# ---------------------------------------------------------------- exposure
def _varint_pair(raw: bytes):
    n, i = _varint(raw, 0)
    d, _ = _varint(raw, i)
    return n, d


_packets_cache: dict = {}
_packets_lock = threading.Lock()


def _meta_packets(info: OsvInfo, stream: int):
    """- all djmd packets of one metadata track, in frame order (cached)"""
    key = (info.path, stream)
    with _packets_lock:
        hit = _packets_cache.get(key)
    if hit is None:
        hit = _read_meta_packets(info, stream)
        with _packets_lock:
            if len(_packets_cache) > 8:
                _packets_cache.clear()
            _packets_cache[key] = hit
    return hit


def _read_meta_packets(info: OsvInfo, stream: int):
    sizes = subprocess.run(
        [tool_path("ffprobe"), "-v", "error", "-select_streams", str(stream), "-show_entries", "packet=size",
         "-of", "csv=p=0", info.path], capture_output=True, text=True)
    data = subprocess.run(
        [tool_path("ffmpeg"), "-v", "error", "-i", info.path, "-map", f"0:{stream}", "-c", "copy", "-f", "data", "-"],
        capture_output=True)
    if sizes.returncode or data.returncode:
        return []
    out, o = [], 0
    for z in sizes.stdout.split():
        z = int(z)
        out.append(data.stdout[o:o + z])
        o += z
    return out


def read_exposure(info: OsvInfo):
    """- exposure (ISO x shutter seconds) per frame for lens 0 and 1, shape (frames, 2)
    - None if the file has no readable exposure data"""
    if len(info.meta_streams) < 2:
        return None
    cols = [[_packet_exposure(p) for p in _meta_packets(info, st)] for st in info.meta_streams[:2]]
    n = min(len(c) for c in cols)
    if n == 0:
        return None
    import numpy as np  # local: keeps probing free of numpy start-up time
    arr = np.array([[cols[0][i], cols[1][i]] for i in range(n)], dtype=float)
    if not np.any(arr > 0):
        return None
    return arr


def read_shutter(info: OsvInfo):
    """- shutter time (seconds) per frame of lens 0 (both lenses expose alike); None if not recorded"""
    return _lens0_series(info, "shutter")


def read_white_balance(info: OsvInfo):
    """- white balance (kelvin) per frame of lens 0 (both lenses alike); None if not recorded"""
    return _lens0_series(info, "wb")


def _lens0_series(info: OsvInfo, key):
    if not info.meta_streams:
        return None
    import numpy as np
    arr = np.array([_camera_block(p).get(key) or np.nan for p in _meta_packets(info, info.meta_streams[0])], float)
    return arr if np.any(arr > 0) else None


def _camera_block(pkt: bytes) -> dict:
    """- ISO, shutter (s), white balance (K) and IMU sample count of one djmd packet
    - camera block: field 3.2; ISO 3.2.3 (float), shutter 3.2.4 (numerator/denominator)"""
    root = _fields(pkt)
    blk = _sub(_sub(root, 3), 2)
    out = {}
    for f, t, v in blk or []:
        if t != 2:
            continue
        m = _fields(v)
        if not m:
            continue
        if f == 3 and m[0][1] == 5:
            out["iso"] = m[0][2]
        elif f == 4 and m[0][1] == 2:
            try:
                n, d = _varint_pair(m[0][2])
                if d:
                    out["shutter"] = n / d
            except IndexError:
                pass
        elif f == 6 and m[0][1] == 0:
            out["wb"] = m[0][2]
    imu = _sub(_sub(_sub(root, 3), 3), 2)
    if imu:
        rec = _sub(imu, 1)
        out["imu"] = sum(1 for f, t, v in rec or [] if f == 3 and t == 2)
    return out


def _summary(values, fmt):
    """- fixed or varying, with range and how often it changed"""
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    changes = sum(1 for a, b in zip(vals, vals[1:]) if a != b)
    uniq = sorted(set(vals))
    common = max(uniq, key=vals.count)
    res = {"fixed": len(uniq) == 1, "value": fmt(common), "changes": changes,
           "min": fmt(min(vals)), "max": fmt(max(vals)), "distinct": len(uniq),
           "share_common": round(vals.count(common) / len(vals), 3)}
    return res


def fmt_shutter(s):
    if s >= 1:
        return f"{s:g} s"
    return f"1/{round(1 / s)} s"


def read_details(info: OsvInfo) -> dict:
    """- everything worth showing about a recording, for the info panel"""
    probe_json = subprocess.run(
        [tool_path("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", info.path],
        capture_output=True, text=True)
    data = json.loads(probe_json.stdout or "{}")
    fmt, streams = data.get("format", {}), data.get("streams", [])
    vid = next((s for s in streams if s.get("codec_type") == "video" and s.get("index") == info.lenses[0].stream), {})
    aud = next((s for s in streams if s.get("codec_type") == "audio"), None)
    d = {
        "file": {"name": os.path.basename(info.path), "size_bytes": int(fmt.get("size") or 0),
                 "recorded": (fmt.get("tags") or {}).get("creation_time"),
                 "device": info.device or (fmt.get("tags") or {}).get("encoder", ""),
                 "bitrate_mbps": round(int(fmt.get("bit_rate") or 0) / 1e6, 1)},
        "video": {"duration": info.duration, "frames": info.frames, "fps": info.fps,
                  "size": f"{'' if info.kind == 'video' else '2 x '}{info.width}x{info.height}", "codec": f"{info.codec.upper()} {vid.get('profile', '')}".strip(),
                  "bit_depth": info.bit_depth},
        "audio": (f"{(aud.get('codec_name') or '').upper()}, {aud.get('channels', '?')} ch, "
                  f"{int(aud.get('sample_rate') or 0) // 1000} kHz") if aud else None,
        "calibrated": info.calibrated,
        "lenses": [{"fx": round(L.fx, 1), "cx": round(L.cx, 1), "cy": round(L.cy, 1),
                    "k": [round(k, 5) for k in L.k]} for L in info.lenses] if info.calibrated else [],
        "camera": None,
    }
    if len(info.meta_streams) >= 2:
        per_lens = [[_camera_block(p) for p in _meta_packets(info, st)] for st in info.meta_streams[:2]]
        n = min(len(x) for x in per_lens)
        if n:
            front = per_lens[0][:n]  # changes counted over time on one lens; both lenses checked below
            cam = {
                "iso": _summary([b.get("iso") for b in front], lambda v: f"{v:g}"),
                "shutter": _summary([b.get("shutter") for b in front], fmt_shutter),
                "wb": _summary([b.get("wb") for b in front], lambda v: f"{v} K"),
            }
            # shutter range: shortest/longest is clearer than min/max of 1/x strings
            sh = [b.get("shutter") for b in front if b.get("shutter")]
            if sh and cam["shutter"]:
                cam["shutter"]["min"], cam["shutter"]["max"] = fmt_shutter(min(sh)), fmt_shutter(max(sh))
            same = sum(1 for a, b in zip(per_lens[0][:n], per_lens[1][:n])
                       if a.get("iso") == b.get("iso") and a.get("shutter") == b.get("shutter"))
            cam["lenses_same_share"] = round(same / n, 3)
            imu = [b.get("imu") for b in per_lens[0][:n] if b.get("imu")]
            cam["imu_per_frame"] = round(sum(imu) / len(imu)) if imu else 0
            ev = [b["iso"] * b["shutter"] for b in per_lens[0][:n] if b.get("iso") and b.get("shutter")]
            if ev:
                cam["exposure_range_stops"] = round(math.log2(max(ev) / min(ev)), 2)
            d["camera"] = cam
    return d


def _packet_exposure(pkt: bytes) -> float:
    """- ISO x shutter of one djmd packet, 0.0 if missing"""
    b = _camera_block(pkt)
    return b["iso"] * b["shutter"] if b.get("iso") and b.get("shutter") else 0.0
