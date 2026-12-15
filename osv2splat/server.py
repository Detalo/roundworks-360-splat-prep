"""Local web server: JSON API + the static UI.

- standard library HTTP server, bound to 127.0.0.1 only
- refuses requests from other sites (Host, Origin, Sec-Fetch-Site)
- caches probe results, preview frames and recording details per file
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from . import __version__, geometry as g, luts, trainers
from .colmap_run import match_estimate
from .extract import grab_frame
from .osv import probe
from .pipeline import JOBS, check_options, start_job
from .tools import IS_MAC, IS_WIN, load_settings, open_folder, platform_name, save_settings, tool_status

STATIC = Path(__file__).parent / "static"
PREVIEW_W, PREVIEW_H = 2048, 1024

_probe_cache: dict = {}
_frame_cache: dict = {}
_details_cache: dict = {}
_cache_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
_probe_locks: dict = {}


def get_info(path):
    """- probe result for an absolute path (cached; parallel requests probe once)"""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("No recording given.")
    p = Path(path.strip()).expanduser()
    if not p.is_absolute():
        raise ValueError("Use the full path to the recording.")
    path = str(p)
    with _cache_lock:
        if path in _probe_cache:
            return _probe_cache[path]
        lock = _probe_locks.setdefault(path, threading.Lock())
    with lock:  # a second request for the same file waits for the first probe instead of probing again
        with _cache_lock:
            if path in _probe_cache:
                return _probe_cache[path]
        if not p.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        info = probe(path)
        with _cache_lock:
            _probe_cache[path] = info
        return info


def preview_jpeg(path, t, lut):
    """- exact frame at time t as a stitched (or letterboxed) JPEG, cached"""
    info = get_info(path)
    t = max(0.0, min(float(t), info.duration - 0.05)) if np.isfinite(float(t)) else 0.0
    key = (info.path, round(t, 2), lut or "")
    with _cache_lock:
        if key in _frame_cache:
            return _frame_cache[key]
    if info.kind == "video":
        _x, _y, bw, bh = g.fit_box(info.width, info.height, PREVIEW_W, PREVIEW_H)
        eq = g.letterbox(grab_frame(info, t, lut or None, scale=(bw, bh)), PREVIEW_W, PREVIEW_H)
    else:
        s = 0.5
        w, h = int(info.lenses[0].width * s) * 2, int(info.lenses[0].height * s)
        frame = grab_frame(info, t, lut or None, scale=(w, h))
        eq = g.equirect_preview(frame, [g.scaled_lens(L, s) for L in info.lenses], PREVIEW_W, PREVIEW_H)
    ok, buf = cv2.imencode(".jpg", eq, [cv2.IMWRITE_JPEG_QUALITY, 88])
    data = buf.tobytes()
    with _cache_lock:
        if len(_frame_cache) > 40:
            _frame_cache.clear()
        _frame_cache[key] = data
    return data


def decode_mask(data_url):
    """- PNG data URL from the UI -> uint8 mask at preview size (255 = keep), or None
    - painted strokes come as opaque alpha"""
    if not data_url:
        return None
    try:
        b = base64.b64decode(str(data_url).split(",", 1)[-1], validate=False)
        img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_UNCHANGED) if b else None
    except (ValueError, cv2.error):
        img = None
    if img is None:
        return None
    if img.ndim == 3 and img.shape[2] == 4:
        # painted strokes are opaque in the alpha channel: alpha > 0 = ignore
        m = np.where(img[:, :, 3] > 127, 0, 255).astype(np.uint8)
    else:
        gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        m = np.where(gray > 127, 255, 0).astype(np.uint8)
    if m.shape != (PREVIEW_H, PREVIEW_W):
        m = cv2.resize(m, (PREVIEW_W, PREVIEW_H), interpolation=cv2.INTER_NEAREST)
    if m.min() == 255:
        return None
    return m


def exposure_summary(path):
    """- do ISO x shutter and white balance change during the recording? sets the default of the switch"""
    path = str(Path(path).expanduser())
    key = ("exposure", path)
    with _cache_lock:
        if key in _details_cache:
            return _details_cache[key]
    from .osv import read_exposure, read_white_balance
    info = get_info(path)
    expo, kelvin = read_exposure(info), read_white_balance(info)
    out = {"data": expo is not None or kelvin is not None, "range_stops": 0.0, "varies": False, "wb_varies": False}
    # shortcut: whole recording, not the chosen start/end; fine for a default the user can change
    if expo is not None:
        front = expo[:, 0][expo[:, 0] > 0]
        out["range_stops"] = round(float(np.log2(front.max() / front.min())) if front.size else 0.0, 2)
        out["varies"] = out["range_stops"] >= 0.1
    if kelvin is not None:
        k = kelvin[kelvin > 0]
        out.update(wb_min=int(k.min()), wb_max=int(k.max()), wb_varies=bool(1e6 / k.min() - 1e6 / k.max() >= 2))
    with _cache_lock:
        _details_cache[key] = out
    return out


def _frame_marks(info, body, fplan, cap=3000):
    """- times of the frames a run will take, and of those left out for standing still, for the timeline"""
    times = fplan.get("times")
    if times is None:   # every frame decoded: one output frame per 1/fps, the sharpest near it
        start = float(body.get("start") or 0)
        fps = float(body.get("fps") or 1)
        times = [start + (i + 0.5) / fps for i in range(int(fplan["count"]))]
    step = max(1, len(times) // cap)
    return {"times": [round(float(t), 2) for t in times[::step]],
            "still_times": [round(float(t), 2) for t in (fplan.get("still_times") or [])][:cap]}


def _in_mp(info):
    from .extract import frame_size
    w, h = frame_size(info)
    return round(w * h / 1e6, 2)


def queue_state():
    """- the queue for the UI, each waiting entry with its time estimate (low, high seconds)"""
    from . import runqueue, timing
    q = runqueue.snapshot()
    for e in q["entries"]:
        u = e.pop("units", None)
        e["options"] = {k: e["options"].get(k) for k in ("fps", "lenses", "preset", "matcher", "colour")}
        if e["status"] == "waiting" and u:
            try:
                est = timing.estimate(u)
                parts = [x for x in (est["frames"], est["colmap"]) if x]
                e["estimate"] = [sum(p[0] for p in parts), sum(p[1] for p in parts)]
            except Exception:  # noqa: BLE001 - an estimate is only a display value
                pass
    return q


def _clock(sec):
    sec = int(round(float(sec)))
    return f"{sec // 60}:{sec % 60:02d}"


def estimate_run(body):
    """- time estimate for Frames and COLMAP from the plan's amounts and the run options"""
    from . import timing
    est = timing.estimate(estimate_units(check_options(body.get("options")), body))
    est["free"] = timing.disk_free(str(body.get("project") or ""))
    return est


def estimate_units(o, body):
    """- the amounts a run works on, from the UI's plan, for the time estimates"""
    from .gpu import colmap_gpu
    p = body.get("plan") or {}

    def num(k):
        v = p.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or v > 1e9:
            raise ValueError(f"plan.{k}: not a number")
        return float(v)
    pairs = p.get("pairs") or {}
    matcher = o.get("matcher") or "sequential"
    if not isinstance(pairs.get(matcher), (int, float)):
        raise ValueError("plan.pairs: missing")
    use_gpu = colmap_gpu()[2] and o.get("colmap_device") != "cpu"
    size = int(o.get("size") or 1600)
    u = {"stages": o.get("stages") or [], "frames": num("frames"), "images": num("images"),
         "decoded": num("decoded"), "source": num("source") if p.get("source") is not None else None,
         "extra_source": num("extra_source") if p.get("extra_source") is not None else None,
         "in_mp": num("in_mp"), "mode": p.get("frame_mode"),
         "decoder": str(body.get("decoder") or "cpu"), "out_mp": size * size / 1e6,
         "pairs": float(pairs[matcher]), "matcher": matcher, "device": "gpu" if use_gpu else "cpu",
         "mapper": o.get("mapper") or "global", "pose_check": o.get("pose_check", True)}
    return u


def _margin(body):
    """- the COLMAP margin in degrees from a plan request, clamped like a run's"""
    from .pipeline import ALIGN_MARGIN
    try:
        return min(20.0, max(0.0, float(body.get("align_margin", ALIGN_MARGIN))))
    except (TypeError, ValueError):
        return ALIGN_MARGIN


def plan(body):
    """- which views survive the mask, and how many frames and images a run makes
    - computed on 1/15 scale lenses, fast enough to run on every change"""
    info = get_info(body["path"])
    mask = decode_mask(body.get("mask"))
    extra = decode_mask(body.get("mask_colmap"))
    margin = _margin(body)
    from .extract import align_mask, frame_plan
    eq_align = align_mask(mask, extra) if extra is not None else None
    if info.kind == "video":
        from .extract import PlainView
        pv = PlainView(info, 512, mask, eq_align, margin)
        keep = pv.keep_fraction
        x0, y0, bw, bh = g.fit_box(info.width, info.height, PREVIEW_W, PREVIEW_H)
        used = int(keep >= float(body.get("min_keep", 0.3)))
        fplan = frame_plan(info, body)
        return {"views": [{"name": "cam", "lens": 0, "keep": round(keep, 3), "used": bool(used),
                           "keep_colmap": round(pv.align_keep_fraction, 3),
                           "points": [[x0, y0], [x0 + bw, y0], [x0 + bw, y0 + bh], [x0, y0 + bh]]}],
                "frames": fplan["count"], "images": fplan["count"] * used, "used": used,
                "pairs": match_estimate([None] * used, fplan["count"], video=True),
                "decoded": fplan["decoded"], "source": fplan.get("source"), "extra_source": fplan.get("extra_source"), "in_mp": _in_mp(info),
                "frame_mode": fplan["mode"], "frame_rate": fplan["rate"], "frame_still": fplan.get("still", 0), "frame_turns": fplan.get("turns", 0),
                "masked": round(float((mask == 0).mean()), 4) if mask is not None else 0.0}
    views = g.make_views(body.get("preset", "standard"), 256, g.lens_indices(body.get("lenses")))
    out = []
    min_keep = float(body.get("min_keep", 0.3))
    for v in views:
        lens = info.lenses[v.lens]
        vm = g.ViewMaps(v, g.scaled_lens(lens, 1 / 15), g.theta_max(lens), mask, eq_align, margin)
        out.append({"name": v.name, "keep": round(vm.keep_fraction, 3), "used": vm.keep_fraction >= min_keep,
                    "keep_colmap": round(vm.align_keep_fraction, 3)})
    outlines = g.view_outlines(views, PREVIEW_W, PREVIEW_H)
    for o, v in zip(outlines, out):
        o.update(v)
    fplan = frame_plan(info, body)
    frames = fplan["count"]
    used = sum(1 for v in out if v["used"])
    marks = _frame_marks(info, body, fplan)
    return {"views": outlines, "frames": frames, "images": frames * used, "used": used,
            "pairs": match_estimate([v for v, o in zip(views, out) if o["used"]], frames),
            "decoded": fplan["decoded"], "source": fplan.get("source"), "extra_source": fplan.get("extra_source"), "in_mp": _in_mp(info), **marks,
            "frame_mode": fplan["mode"], "frame_rate": fplan["rate"], "frame_still": fplan.get("still", 0), "frame_turns": fplan.get("turns", 0),
            "masked": round(float((mask == 0).mean()), 4) if mask is not None else 0.0}


def update_state():
    """- whether the app can restart itself after an update, and what the last update did"""
    from . import update
    return {"restartable": os.environ.get("ROUNDWORKS_CHILD") == "1", "last": update.last_result()}


MODEL_POINTS = 80_000   # points sent to the 3D view; more only slows the browser down


def model_3d(project):
    """- the project's COLMAP model for the 3D view: points with colour, camera path with directions
    - the model is levelled when the camera recorded gravity: down is +y"""
    import struct
    from .posecheck import frame_path
    p = Path(project).expanduser()
    model = p / "sparse" / "0"
    if not (model / "points3D.bin").exists():
        raise ValueError("This project has no COLMAP model yet.")
    times = {}
    try:
        meta = json.loads((p / "colmap" / "views.json").read_text())
        times = {f"f{f['index']:05d}": f.get("time", f["index"]) for f in meta.get("frames", [])}
    except (OSError, ValueError, KeyError):
        pass
    xyz, rgb = [], []
    with open(model / "points3D.bin", "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        for _ in range(n):
            f.read(8)
            xyz.append(struct.unpack("<3d", f.read(24)))
            rgb.append(f.read(3))
            f.read(8)
            tl = struct.unpack("<Q", f.read(8))[0]
            f.seek(tl * 8, 1)
    pts = np.array(xyz, dtype=np.float32).reshape(-1, 3)
    col = np.frombuffer(b"".join(rgb), dtype=np.uint8).reshape(-1, 3)
    if len(pts) > MODEL_POINTS:
        keep = np.random.default_rng(0).choice(len(pts), MODEL_POINTS, replace=False)
        pts, col = pts[keep], col[keep]
    keys, t, C, R = frame_path(model, times)
    frames = []
    for k, tt, c, r in zip(keys, t, C, R):
        fr = {"key": k, "time": round(float(tt), 3), "c": [round(float(x), 4) for x in c]}
        if r is not None:   # camera-to-world of the reference view: its z axis looks forward, -y is up
            fr["f"] = [round(float(x), 4) for x in r[:, 2]]
            fr["u"] = [round(float(x), 4) for x in -r[:, 1]]
        frames.append(fr)
    return {"points": np.round(pts, 3).ravel().tolist(), "colors": col.ravel().tolist(),
            "total_points": n, "frames": frames,
            "floor_set": (p / "colmap" / "sparse_before_floor" / "images.bin").exists(),
            "splat": any((p / "splat").glob("*.ply")) if (p / "splat").is_dir() else False}


def project_state(project):
    """- what an existing project folder contains (frames, views, model)"""
    p = Path(project).expanduser()
    st = {"exists": p.exists(), "frames": 0, "views": 0, "registered": 0, "sparse": False}
    vj = p / "colmap" / "views.json"
    if vj.exists():
        try:
            meta = json.loads(vj.read_text())
            st["frames"] = meta.get("count", 0)
            st["recordings"] = len({f.get("source", 0) for f in meta.get("frames", [])}) or 1
            st["views"] = len(meta.get("views", []))
        except ValueError:
            pass
    if (p / "sparse" / "0" / "images.bin").exists():
        from .colmap_run import read_images_bin, count_points
        st["sparse"] = True
        st["registered"] = len(read_images_bin(p / "sparse" / "0" / "images.bin"))
        st["points"] = count_points(p / "sparse" / "0" / "points3D.bin")
    pc = p / "colmap" / "posecheck.json"
    if pc.exists():
        try:
            st["report"] = json.loads(pc.read_text())
        except ValueError:
            pass
    from .quality import eval_dir
    st["quality"] = eval_dir(p) is not None
    tj = p / "colmap" / "timings.json"
    if tj.exists():
        try:
            st["timings"] = {"text": json.loads(tj.read_text())["text"]}
        except (ValueError, KeyError):
            pass
    pj = p / "project.json"
    if pj.exists():
        try:
            st["saved"] = json.loads(pj.read_text())
        except ValueError:
            pass
    return st


def pick(kind):
    """- native file or folder dialog (AppleScript, PowerShell, else Tk); '' if cancelled"""
    prompts = {"osv": "Choose an Osmo 360 .OSV file or a video", "folder": "Choose a folder",
               "lut": "Choose a .cube LUT", "exe": "Choose the program"}
    prompt = prompts.get(kind, "Choose")
    try:
        if IS_MAC:
            if kind == "folder":
                script = f'POSIX path of (choose folder with prompt "{prompt}")'
            else:
                script = f'POSIX path of (choose file with prompt "{prompt}")'
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
            p = r.stdout.strip()
            if kind == "exe" and p.endswith(".app/"):
                cand = list(Path(p, "Contents", "MacOS").glob("*"))
                p = str(cand[0]) if cand else p
            return p
        if IS_WIN:
            if kind == "folder":
                ps = ("Add-Type -AssemblyName System.Windows.Forms;$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                      f"$d.Description='{prompt}';if($d.ShowDialog() -eq 'OK'){{$d.SelectedPath}}")
            else:
                filt = {"osv": "Recordings|*.osv;*.OSV;*.mp4;*.MP4;*.mov;*.MOV;*.m4v;*.mkv|Osmo 360 video|*.osv;*.OSV|All files|*.*", "lut": "LUT|*.cube|All files|*.*",
                        "exe": "Programs|*.exe;*.bat|All files|*.*"}.get(kind, "All files|*.*")
                ps = ("Add-Type -AssemblyName System.Windows.Forms;$d=New-Object System.Windows.Forms.OpenFileDialog;"
                      f"$d.Title='{prompt}';$d.Filter='{filt}';if($d.ShowDialog() -eq 'OK'){{$d.FileName}}")
            r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                               capture_output=True, text=True, timeout=600)
            return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        p = filedialog.askdirectory() if kind == "folder" else filedialog.askopenfilename()
        root.destroy()
        return p or ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- handler
MAX_BODY = 64 << 20  # the mask is a PNG data URL of a 2048x1024 image, far below this


class Handler(BaseHTTPRequestHandler):
    server_version = "osv2splat/" + __version__
    timeout = 30  # a client that sends less than it announced must not hold a thread forever

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _err(self, e, code=400):
        self._send(code, {"error": str(e)})

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Bad Content-Length.") from None
        if not 0 <= n <= MAX_BODY:
            raise ValueError("Request too large.")
        b = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(b, dict):
            raise ValueError("Expected a JSON object.")
        return b

    def _cross_site(self):
        """Browsers mark requests a page on another site makes (an <img>, fetch, form)."""
        return self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):  # noqa: N802
        if not self._host_ok() or (self.path.startswith("/api/") and self._cross_site()):
            return self._send(403, {"error": "forbidden"})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/status":
                return self._send(200, {"version": __version__, "platform": platform_name(),
                                        "tools": tool_status(), "settings": load_settings(),
                                        "templates": trainers.templates(),
                                        "dji_lut": str(luts.dji_lut_path()) if luts.dji_lut_available() else None,
                                        "update": update_state(),
                                        "presets": {k: {"views": len(v["dirs"]) * 2,
                                                        "fov": v["fov"]} for k, v in g.PRESETS.items()}})
            if u.path == "/api/versions":
                from . import versions
                return self._send(200, versions.report())
            if u.path == "/api/frame":
                data = preview_jpeg(q["path"], float(q.get("t", 0)), q.get("lut"))
                return self._send(200, data, "image/jpeg")
            if u.path == "/api/quality/img":
                from . import quality
                proj = Path(q.get("project", "")).expanduser()
                if not (proj / "colmap" / "views.json").exists():
                    return self._send(404, {"error": "not a Roundworks project"})
                return self._send(200, quality.thumb(proj, q.get("name", ""), q.get("kind", "")), "image/jpeg")
            if u.path == "/api/thumb":
                from . import thumbs
                ts = thumbs.get(get_info(q["path"]), q.get("lut"), start=False)
                i = int(q.get("i", -1))
                if not ts or not 0 <= i < len(ts.jpegs):
                    return self._send(404, {"error": "not ready"})
                return self._send(200, ts.jpegs[i], "image/jpeg")
            if u.path == "/api/job":
                job = JOBS.get(q.get("id", ""))
                if not job:
                    return self._send(404, {"error": "unknown job"})
                return self._send(200, job.snapshot(int(q.get("since", 0))))
            if u.path == "/api/queue":
                return self._send(200, queue_state())
            if u.path == "/api/jobs":
                running = [j.snapshot(10**9) for j in JOBS.values() if j.state["status"] == "running"]
                return self._send(200, {"running": running})
            # static
            rel = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            f = (STATIC / rel).resolve()
            if STATIC.resolve() not in f.parents and f != STATIC.resolve() or not f.is_file():
                return self._send(404, "not found", "text/plain")
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            return self._send(200, f.read_bytes(), ctype)
        except FileNotFoundError as e:
            return self._err(e, 404)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._err(e, 500)

    def do_POST(self):  # noqa: N802
        if (not self._host_ok() or self._cross_site()
                or self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}")):
            return self._send(403, {"error": "forbidden"})
        u = urlparse(self.path)
        try:
            if u.path == "/api/update/upload":
                from . import update
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    raise ValueError("Bad Content-Length.") from None
                return self._send(200, update.save_upload(self.rfile.read, n))
            b = self._body()
            if u.path == "/api/update/apply":
                from . import update
                if any(j.state["status"] == "running" for j in JOBS.values()):
                    raise ValueError("A run is still going. Let it finish or cancel it, then update.")
                res = update.apply(lambda m: print(m, flush=True))
                res["restart"] = os.environ.get("ROUNDWORKS_CHILD") == "1"
                if res["restart"]:
                    # answer first, then hand over to the supervisor, which starts the new version
                    threading.Timer(0.5, lambda: os._exit(update.RESTART)).start()
                return self._send(200, res)
            if u.path == "/api/probe":
                info = get_info(b["path"])
                d = info.to_dict()
                src = Path(info.path)
                d["suggested_project"] = str(src.parent / (src.stem.replace(" ", "_") + "_splat"))
                from .gpu import decoder_label, pick_decoder
                dec = pick_decoder(info)
                d["decoder"] = dec
                d["decoder_label"] = decoder_label(dec)
                return self._send(200, d)
            if u.path == "/api/details":
                path = str(Path(b["path"]).expanduser())
                with _cache_lock:
                    hit = _details_cache.get(path)
                if hit is None:
                    from .osv import read_details
                    hit = read_details(get_info(path))
                    with _cache_lock:
                        _details_cache[path] = hit
                return self._send(200, hit)
            if u.path == "/api/thumbs":
                from . import thumbs
                return self._send(200, thumbs.get(get_info(b["path"]), b.get("lut")).status())
            if u.path == "/api/exposure":
                return self._send(200, exposure_summary(b["path"]))
            if u.path == "/api/check":
                info = get_info(b.get("path"))   # checks the path; the probe is cached
                key = ("check", info.path)
                with _cache_lock:
                    hit = _details_cache.get(key)
                if hit is None:
                    from .material import assess
                    hit = assess(info)
                    with _cache_lock:
                        _details_cache[key] = hit
                return self._send(200, hit)
            if u.path == "/api/plan":
                info = get_info(b["path"])
                return self._send(200, plan(check_options(b, info.duration, info.fps)))
            if u.path == "/api/estimate":
                return self._send(200, estimate_run(b))
            if u.path == "/api/project":
                return self._send(200, project_state(b["project"]))
            if u.path.startswith("/api/queue/"):
                from . import runqueue
                what = u.path.rsplit("/", 1)[-1]
                if what == "add":
                    info = get_info(b["path"])
                    opts = check_options({**(b.get("options") or {}), "stages": runqueue.STAGES},
                                         info.duration, info.fps)
                    mask_png, extra_png = None, None
                    if b.get("mask") and decode_mask(b["mask"]) is not None:
                        mask_png = base64.b64decode(str(b["mask"]).split(",", 1)[-1])
                    if b.get("mask_colmap") and decode_mask(b["mask_colmap"]) is not None:
                        extra_png = base64.b64decode(str(b["mask_colmap"]).split(",", 1)[-1])
                    try:
                        units = estimate_units(opts, b) if b.get("plan") else None
                    except (ValueError, TypeError, KeyError):
                        units = None
                    project = Path(str(b.get("project") or "")).expanduser()
                    if not str(project).strip() or not project.is_absolute():
                        raise ValueError("Choose a project folder (a full path).")
                    start, end = opts.get("start") or 0, opts.get("end") or info.duration
                    label = f"{Path(info.path).name} · {_clock(start)}–{_clock(end)}"
                    runqueue.add(info.path, project, opts, mask_png, units, label, extra_png)
                elif what == "remove":
                    runqueue.remove(str(b.get("id", "")))
                elif what == "clear":
                    runqueue.clear_finished()
                elif what in ("pause", "resume"):
                    runqueue.set_paused(what == "pause")
                else:
                    return self._send(404, {"error": "not found"})
                return self._send(200, queue_state())
            if u.path == "/api/debug":
                from . import debugreport
                job = JOBS.get(b.get("id") or "")
                proj = (b.get("project") or "").strip() or (job.state["project"] if job else "")
                if job and job.state["status"] == "running":
                    return self._send(409, {"error": "The run is still going. Make the report when it has finished."})
                if not proj and not job:
                    return self._send(400, {"error": "Choose a project first."})
                st = job.snapshot(0) if job and str(job.project) == str(Path(proj).expanduser()) else None
                text = debugreport.build(Path(proj).expanduser() if proj else None, st)
                return self._send(200, {"text": text,
                                        "name": f"roundworks-debug-{__version__}-{time.strftime('%Y%m%d-%H%M')}.txt"})
            if u.path == "/api/quality":
                from . import quality
                return self._send(200, quality.report(b["project"]) or {"count": 0})
            if u.path == "/api/automask":
                from . import automask
                info = get_info(b["path"])
                if info.kind != "osv":
                    raise ValueError("Auto mask works on 360° recordings (.OSV).")
                start = max(0.0, float(b.get("start") or 0))
                end = min(info.duration, float(b.get("end") or info.duration))
                m, share = automask.suggest(info, start, max(end, start), PREVIEW_W, PREVIEW_H)
                rgba = np.zeros((PREVIEW_H, PREVIEW_W, 4), np.uint8)
                rgba[..., 3] = m    # the UI's mask: opaque = ignored
                ok, buf = cv2.imencode(".png", rgba)
                return self._send(200, {"mask": "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode(),
                                        "share": round(share, 4)})
            if u.path == "/api/model3d":
                return self._send(200, model_3d(b["project"]))
            if u.path == "/api/floor":
                from .posecheck import set_floor
                if any(j.state["status"] == "running" for j in JOBS.values()):
                    raise ValueError("A run is going: set the floor when it has finished.")
                proj = Path(str(b.get("project") or "")).expanduser()
                pts = b.get("points")
                if not b.get("undo") and (not isinstance(pts, list) or len(pts) != 3
                                          or not all(isinstance(q, list) and len(q) == 3 for q in pts)):
                    raise ValueError("Pick three points on the floor.")
                return self._send(200, set_floor(proj, None if b.get("undo") else [[float(x) for x in q] for q in pts],
                                                 bool(b.get("undo")), lambda m: print(m, flush=True)))
            if u.path == "/api/run":
                info = get_info(b["path"]) if b.get("path") else None
                opts = check_options(b.get("options"), info and info.duration, info and info.fps)
                if "extract" in opts["stages"] and not info:
                    raise ValueError("Open a recording first.")
                mask = decode_mask(b.get("mask"))
                extra = decode_mask(b.get("mask_colmap"))
                try:
                    units = estimate_units(opts, b) if b.get("plan") else None
                except (ValueError, TypeError, KeyError):
                    units = None   # no time left shown; the run itself does not need it
                job = start_job(info.path if info else "", Path(str(b.get("project") or "")).expanduser(), opts, mask,
                                units, extra)
                return self._send(200, {"id": job.id})
            if u.path == "/api/cancel":
                job = JOBS.get(b.get("id", ""))
                if job:
                    job.cancel.set()
                return self._send(200, {"ok": True})
            if u.path == "/api/lut/dji":
                p = luts.ensure_dji_lut(lambda m: print(m, flush=True))
                if not p:
                    return self._send(502, {"error": "Could not download DJI's LUT. Check the internet connection."})
                return self._send(200, {"path": str(p)})
            if u.path == "/api/pick":
                return self._send(200, {"path": pick(b.get("kind", "osv"))})
            if u.path == "/api/open":
                p = Path(str(b.get("path") or "")).expanduser()
                ok = p.is_absolute() and p.is_dir()
                if ok:
                    open_folder(str(p))
                return self._send(200, {"ok": ok})
            if u.path == "/api/settings":
                save_settings(b)
                return self._send(200, {"ok": True, "tools": tool_status(), "templates": trainers.templates()})
            return self._send(404, {"error": "unknown endpoint"})
        except KeyError as e:
            return self._err(f"Missing value: {e}")
        except (ValueError, TypeError, FileNotFoundError, RuntimeError, OSError) as e:
            return self._err(e)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._err(e, 500)


def main():
    """- serve on the first free port from 8790
    - started by the user: runs the server as a child process, so an update can restart it"""
    from . import update
    if os.environ.get("ROUNDWORKS_CHILD") != "1":
        sys.exit(update.supervise(sys.argv[1:], dict(os.environ)))
    if update.PENDING.exists():
        threading.Timer(update.START_GRACE, update.confirm).start()   # still running: the update stands
    port = int(os.environ.get("OSV2SPLAT_PORT", "8790"))
    srv = None
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            port = p
            break
        except OSError:
            continue
    if not srv:
        sys.exit("No free port found.")
    url = f"http://127.0.0.1:{port}/"
    print(f"Roundworks {__version__} running at {url}  (Ctrl+C to stop)", flush=True)
    if os.environ.get("OSV2SPLAT_NO_QUEUE") != "1":
        from . import runqueue
        from .pipeline import start_job as _start
        runqueue.start_worker(JOBS, _start, get_info,
                              lambda png: decode_mask(base64.b64encode(png).decode()))
    if os.environ.get("OSV2SPLAT_NO_BROWSER") != "1":
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()


if __name__ == "__main__":
    main()
