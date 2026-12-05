"""Versions of the programs Roundworks uses: tested, installed, newest.

- TESTED: the versions this Roundworks release was built and tested against; the installer
  downloads exactly these (raised with a Roundworks release once a newer one is tested)
- installed: asked from the program itself
- newest: the latest release on GitHub, checked at most once a day and only shown, never installed
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import urllib.request

from .tools import CONFIG_DIR, find_tool, tool_env, utf8

# key: (GitHub repository, release tag the installer uses, version as the program reports it)
TESTED = {
    "colmap": ("colmap/colmap", "4.2.1", "4.2.1"),
    "brush": ("ArthurBrussee/brush", "v0.3.0", "0.3.0"),
}
RELEASES = {"colmap": "https://github.com/colmap/colmap/releases",
            "brush": "https://github.com/ArthurBrussee/brush/releases"}
CACHE = CONFIG_DIR / "latest_versions.json"
CHECK_EVERY = 24 * 3600

_VER = re.compile(r"(\d+\.\d+(?:\.\d+)?)")
_installed: dict = {}
_lock = threading.Lock()


def _num(v: str):
    m = _VER.search(v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(a: str, b: str) -> bool:
    """- version a is newer than b"""
    na, nb = _num(a), _num(b)
    if not na or not nb:
        return False
    n = max(len(na), len(nb))
    return na + (0,) * (n - len(na)) > nb + (0,) * (n - len(nb))


def installed(key: str) -> str:
    """- the version the installed program reports, '' when unknown (cached per path)"""
    path = find_tool(key)
    if not path:
        return ""
    with _lock:
        if path in _installed:
            return _installed[path]
    exe, env = tool_env(key, path)
    args = {"colmap": [exe, "version"], "brush": [exe, "--version"],
            "ffmpeg": [exe, "-version"], "ffprobe": [exe, "-version"]}.get(key)
    v = ""
    if args:
        try:
            r = subprocess.run(args, capture_output=True, timeout=20, env=env, **utf8())
            out = (r.stdout + r.stderr).strip()
            if key in ("ffmpeg", "ffprobe"):
                m = re.search(r"version (\S+)", out)
                v = m.group(1) if m else ""
            else:
                m = _VER.search(out)
                v = m.group(1) if m else ""
        except (OSError, subprocess.TimeoutExpired):
            v = ""
    with _lock:
        _installed[path] = v
    return v


def _fetch_latest(repo: str) -> str:
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": "Roundworks", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        tag = json.load(r).get("tag_name", "")
    m = _VER.search(tag)
    return m.group(1) if m else ""


def latest() -> dict:
    """- newest released version per program, from a cache refreshed at most once a day"""
    try:
        cached = json.loads(CACHE.read_text())
    except (OSError, ValueError):
        cached = {}
    if time.time() - cached.get("checked", 0) < CHECK_EVERY:
        return cached.get("versions", {})
    found = {}
    for key, (repo, _, _) in TESTED.items():
        try:
            v = _fetch_latest(repo)
            if v:
                found[key] = v
        except (OSError, ValueError):
            found = cached.get("versions", {})   # offline: keep what we knew
            break
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"checked": time.time(), "versions": found}))
    except OSError:
        pass
    return found


def report() -> dict:
    """- per program: installed, tested and newest version, and where to get it"""
    new = latest()
    out = {}
    for key in ("ffmpeg", "colmap", "brush"):
        inst = installed(key)
        t = TESTED.get(key)
        e = {"installed": inst, "tested": t[2] if t else None, "latest": new.get(key), "releases": RELEASES.get(key)}
        e["newer_available"] = bool(t and e["latest"] and newer(e["latest"], t[2]))
        e["untested"] = bool(t and inst and inst != t[2])
        out[key] = e
    return out
