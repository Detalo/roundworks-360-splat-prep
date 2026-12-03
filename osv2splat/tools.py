"""Find external programs (FFmpeg, COLMAP, Brush, LichtFeld Studio), settings, image I/O.

- order: path set in the app, then PATH, then the usual install folders
- settings live in ~/.osv2splat/settings.json
"""
from __future__ import annotations

import glob
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

CONFIG_DIR = Path.home() / ".osv2splat"
SETTINGS_FILE = CONFIG_DIR / "settings.json"

TOOLS = {
    "ffmpeg": {"label": "FFmpeg", "names": ["ffmpeg"]},
    "ffprobe": {"label": "FFprobe", "names": ["ffprobe"]},
    "colmap": {"label": "COLMAP", "names": ["colmap", "COLMAP"]},
    "brush": {"label": "Brush", "names": ["brush", "brush_app"]},
    "lichtfeld": {"label": "LichtFeld Studio", "names": ["LichtFeld-Studio", "lichtfeld-studio"]},
}


def _candidates(key: str) -> list[str]:
    """- usual install locations of a program on this system"""
    home = str(Path.home())
    if IS_WIN:
        pf = [os.environ.get("ProgramFiles", r"C:\Program Files"),
              os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
              os.environ.get("LOCALAPPDATA", home + r"\AppData\Local")]
        pats = {
            "ffmpeg": [r"{p}\ffmpeg\bin\ffmpeg.exe", r"C:\ffmpeg\bin\ffmpeg.exe",
                       home + r"\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe"],
            "ffprobe": [r"{p}\ffmpeg\bin\ffprobe.exe", r"C:\ffmpeg\bin\ffprobe.exe",
                        home + r"\AppData\Local\Microsoft\WinGet\Links\ffprobe.exe"],
            "colmap": [r"{p}\COLMAP*\COLMAP.bat", r"{p}\COLMAP*\bin\colmap.exe", r"C:\COLMAP*\bin\colmap.exe",
                       r"C:\COLMAP*\COLMAP.bat"],
            "brush": [r"{p}\Brush*\brush*.exe", home + r"\Downloads\brush*\brush*.exe", home + r"\Brush*\brush*.exe"],
            "lichtfeld": [r"{p}\LichtFeld*\**\LichtFeld-Studio.exe", r"{p}\LichtFeld*\LichtFeld-Studio.exe",
                          home + r"\LichtFeld*\**\LichtFeld-Studio.exe"],
        }[key]
        out = []
        for pat in pats:
            for p in pf:
                out += glob.glob(pat.replace("{p}", p), recursive=True)
        return out
    pats = {
        "ffmpeg": ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"],
        "ffprobe": ["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"],
        "colmap": ["/opt/homebrew/bin/colmap", "/usr/local/bin/colmap",
                   "/Applications/COLMAP.app/Contents/MacOS/colmap"],
        "brush": [home + "/Applications/Brush/brush_app", home + "/Applications/Brush*/brush_app", "/Applications/Brush/brush_app",
                  "/Applications/Brush.app/Contents/MacOS/*", home + "/Applications/Brush.app/Contents/MacOS/*",
                  home + "/.cargo/bin/brush_app", home + "/.cargo/bin/brush", "/opt/homebrew/bin/brush"],
        "lichtfeld": ["/usr/local/bin/LichtFeld-Studio", home + "/LichtFeld-Studio/build/LichtFeld-Studio"],
    }[key]
    out = []
    for pat in pats:
        out += glob.glob(pat)
    return out


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cur = load_settings()
    cur.update(data)
    SETTINGS_FILE.write_text(json.dumps(cur, indent=2))


def find_tool(key: str) -> str | None:
    """- path of a program, or None"""
    s = load_settings().get("paths", {}).get(key)
    if s and Path(s).exists():
        return s
    for name in TOOLS[key]["names"]:
        p = shutil.which(name)
        if p:
            return p
    for c in _candidates(key):
        if Path(c).is_file():
            return c
    return None


def tool_path(key: str) -> str:
    """- path of a program; FileNotFoundError with a hint if missing"""
    p = find_tool(key)
    if not p:
        raise FileNotFoundError(f"{TOOLS[key]['label']} was not found. Set its path in Settings.")
    return p


def utf8() -> dict:
    """- subprocess arguments for UTF-8 text (Windows defaults to cp1252, breaks on umlauts)"""
    return {"text": True, "encoding": "utf-8", "errors": "replace"}


def tool_env(key: str, path: str):
    """- (executable, env) to run a program
    - Windows COLMAP.bat: call bin\\colmap.exe directly, so cancelling stops COLMAP itself"""
    env = os.environ.copy()
    if IS_WIN and key == "colmap" and path.lower().endswith(".bat"):
        root = Path(path).parent
        exe = root / "bin" / "colmap.exe"
        if exe.is_file():
            env["PATH"] = os.pathsep.join([str(root / "lib"), str(root / "bin"), env.get("PATH", "")])
            plugins = root / "plugins"
            env["QT_PLUGIN_PATH"] = str(plugins if plugins.is_dir() else root / "lib")
            return str(exe), env
    return path, env


def tool_status(with_gpu: bool = True) -> dict:
    """- found programs, plus COLMAP's GPU support, for the Programs list"""
    out = {}
    for key, meta in TOOLS.items():
        p = find_tool(key)
        out[key] = {"label": meta["label"], "path": p, "found": bool(p)}
    if out["colmap"]["found"] and with_gpu:
        from .gpu import colmap_gpu, nvidia_label
        line, cuda, use, reason = colmap_gpu()
        out["colmap"].update(version=line, cuda=cuda, gpu=use, gpu_note=reason)
        out["nvidia"] = nvidia_label()
    return out


def platform_name() -> str:
    return "windows" if IS_WIN else ("mac" if IS_MAC else "linux")


def open_folder(path: str) -> None:
    if IS_WIN:
        os.startfile(path)  # noqa: S606 - opens Explorer
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def imwrite(path, img, params=None) -> None:
    """- cv2.imwrite that also works with umlauts and dashes in Windows paths"""
    import cv2
    ext = Path(path).suffix or ".png"
    ok, buf = cv2.imencode(ext, img, params or [])
    if not ok:
        raise RuntimeError(f"Could not encode {Path(path).name}")
    with open(path, "wb") as f:
        f.write(buf.tobytes())


def imread(path, flags=None):
    """- cv2.imread that also works with umlauts in Windows paths"""
    import cv2
    import numpy as np
    data = np.fromfile(str(path), np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR if flags is None else flags)
