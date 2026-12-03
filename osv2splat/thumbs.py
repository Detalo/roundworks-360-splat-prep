"""Small stitched previews of every keyframe, for fast scrubbing.

- one ffmpeg pass over the keyframes only, in the background (132 s of 8K: ~7 s)
- far cheaper than one ffmpeg start and seek per preview
- the UI shows the nearest keyframe at once, then loads the exact frame
"""
from __future__ import annotations

import subprocess
import threading

import cv2
import numpy as np

from . import geometry as g
from .extract import ffmpeg_cmd

THUMB_W, THUMB_H = 1024, 512
LENS_W = 640  # decode size per lens; enough for a 1024 px wide panorama

_lock = threading.Lock()
_sets: dict = {}  # (path, lut) -> ThumbSet


class ThumbSet:
    def __init__(self, info, lut):
        self.info, self.lut = info, lut or None
        self.times = list(info.keyframes)
        self.jpegs: list = []
        self.done = False
        self.error = None
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def status(self):
        return {"times": self.times, "ready": len(self.jpegs), "done": self.done, "error": self.error}

    def _run(self):
        from .gpu import pick_decoder
        info = self.info
        if info.kind == "video":
            lenses = None
            _x, _y, w, h = g.fit_box(info.width, info.height, THUMB_W, THUMB_H)
        else:
            s = LENS_W / info.lenses[0].width
            lenses = [g.scaled_lens(L, s) for L in info.lenses]
            w, h = lenses[0].width * 2, lenses[0].height
        size = w * h * 3
        try:
            for dec in dict.fromkeys([pick_decoder(info), "cpu"]):
                cmd = ffmpeg_cmd(info, None, None, None, self.lut, decoder=dec, scale=(w, h), keyframes=True)
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                try:
                    while len(self.jpegs) < len(self.times) and not self.stop.is_set():
                        raw = p.stdout.read(size)
                        if len(raw) < size:
                            break
                        frame = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
                        eq = (g.letterbox(frame, THUMB_W, THUMB_H) if lenses is None
                              else g.equirect_preview(frame, lenses, THUMB_W, THUMB_H))
                        self.jpegs.append(cv2.imencode(".jpg", eq, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes())
                finally:
                    p.kill()
                    p.stdout.close()
                    p.wait()
                if self.jpegs:  # a decoder that produced frames is good enough; don't start over on the CPU
                    break
            if not self.jpegs:
                self.error = "ffmpeg produced no keyframes"
        except Exception as e:  # noqa: BLE001  (previews are optional; scrubbing falls back to exact frames)
            self.error = str(e)
        finally:
            self.done = True


def get(info, lut, start=True):
    """- preview set for a recording and LUT; starts it (or retries a failed one) if asked"""
    key = (info.path, lut or "")
    with _lock:
        ts = _sets.get(key)
        if ts is not None and ts.done and ts.error and start:  # failed earlier: try once more
            del _sets[key]
            ts = None
        if ts is None and start:
            if len(_sets) >= 4:  # ~50 kB per keyframe; keep only the last few recordings/LUTs
                _sets.pop(next(iter(_sets))).stop.set()
            ts = _sets[key] = ThumbSet(info, lut)
        return ts
