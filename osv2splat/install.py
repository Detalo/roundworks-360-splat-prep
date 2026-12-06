"""Install the programs Roundworks needs, as far as that can be automated.

    python -m osv2splat.install            show what is missing and install it
    python -m osv2splat.install --dry-run  only show the plan

- macOS: FFmpeg and COLMAP via Homebrew (COLMAP zip without it), Brush from GitHub
- Windows: FFmpeg (BtbN), COLMAP (CUDA build for a usable NVIDIA GPU) and Brush from GitHub
- both: DJI's LUT from DJI
- every GitHub download is checked against its published SHA-256
- by hand, with instructions: Homebrew itself, the NVIDIA driver, LichtFeld Studio
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from .tools import CONFIG_DIR, IS_MAC, IS_WIN, find_tool, load_settings, save_settings

UA = "Roundworks-installer"
TOOLS_DIR = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "OSV2Splat" / "tools"
             if IS_WIN else CONFIG_DIR / "tools")
BRUSH_MAC_DIR = Path.home() / "Applications" / "Brush"
OLD_GPU_DIR = TOOLS_DIR / "colmap-cuda12"   # COLMAP 4.0.4 for Pascal/Volta cards, see gpu.OLD_GPU_COLMAP


# ---------------------------------------------------------------- helpers
def say(msg=""):
    print(msg, flush=True)


def latest_assets(repo, tag=None):
    """- (tag, files) of a GitHub release: the given tag, else the latest"""
    where = f"tags/{tag}" if tag else "latest"
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/{where}",
                                 headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    return data.get("tag_name", ""), data.get("assets", [])


def pick(assets, pattern):
    """- first release file whose name matches the pattern"""
    rx = re.compile(pattern)
    hits = [a for a in assets if rx.fullmatch(a["name"])]
    return hits[0] if hits else None


def pick_ffmpeg_win(assets):
    """- newest stable Windows FFmpeg build, else the master build"""
    stable = []
    for a in assets:
        m = re.fullmatch(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-[\d.]+\.zip", a["name"])
        if m:
            stable.append(((int(m.group(1)), int(m.group(2))), a))
    if stable:
        return max(stable, key=lambda x: x[0])[1]
    return pick(assets, r"ffmpeg-master-latest-win64-gpl\.zip")


def expected_sha256(asset):
    """- SHA-256 GitHub publishes for a release file, or None"""
    d = asset.get("digest") or ""
    return d.split(":", 1)[1].lower() if d.startswith("sha256:") else None


def download(url, size, dest: Path, sha256=None):
    """- download to dest; size and SHA-256 must match, else the file is deleted"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    got, last = 0, -1
    h = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total = size or int(r.headers.get("Content-Length") or 0)
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                pct = int(got * 100 / total) if total else 0
                if pct // 10 != last:
                    last = pct // 10
                    say(f"    {got >> 20} of {total >> 20} MB")
        if size and got != size:
            raise RuntimeError(f"incomplete download: {got} of {size} bytes")
        if sha256 and h.hexdigest() != sha256:
            raise RuntimeError(f"checksum mismatch for {dest.name}: expected {sha256}, got {h.hexdigest()}. "
                               "The file was deleted; nothing was installed.")
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    os.replace(part, dest)
    if sha256:
        say("    SHA-256 checked")


def unpack(archive: Path, dest: Path):
    """- unpack into a fresh folder, including a zip inside the zip (COLMAP for macOS)"""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    _unpack_into(archive, dest)
    # some releases wrap the real package in a second zip (COLMAP for macOS: COLMAP-mac.zip with COLMAP.app)
    for inner in list(dest.glob("*.zip")):
        _unpack_into(inner, dest)
        inner.unlink()
    archive.unlink()


def _unpack_into(archive: Path, dest: Path):
    if IS_MAC and archive.name.endswith(".zip"):
        # ditto keeps symlinks and permissions inside .app bundles; Python's zipfile turns
        # symlinks into plain files, which breaks bundled frameworks
        subprocess.run(["ditto", "-x", "-k", str(archive), str(dest)], check=True)
    elif archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
            # zipfile drops the executable bit; restore it for files that had it
            for info in z.infolist():
                mode = (info.external_attr >> 16) & 0o777
                if mode & 0o111:
                    os.chmod(dest / info.filename, mode)
    else:
        with tarfile.open(archive) as t:
            try:
                t.extractall(dest, filter="data")
            except TypeError:  # Python < 3.10.12 has no extraction filters
                t.extractall(dest)


def find_file(root: Path, names):
    for dirpath, _, files in os.walk(root):
        for n in names:
            if n in files:
                return Path(dirpath) / n
    return None


def remember(key, path):
    paths = load_settings().get("paths", {})
    paths[key] = str(path)
    save_settings({"paths": paths})


def has_nvidia():
    """- True for an NVIDIA GPU that COLMAP's CUDA build can use (Turing or newer)"""
    from .gpu import nvidia_usable_for_colmap
    return nvidia_usable_for_colmap()[0]


def brew():
    for c in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if Path(c).exists():
            return c
    return shutil.which("brew")


# ---------------------------------------------------------------- plan
def plan():
    """- install steps for this system: dict(key, label, action, detail, run)"""
    steps = []
    missing = {k: not find_tool(k) for k in ("ffmpeg", "ffprobe", "colmap", "brush")}

    from . import luts
    if not luts.dji_lut_available():
        steps.append(dict(key="dji_lut", label="DJI Osmo 360 LUT", action="download",
                          detail=f"{luts.DJI_LUT_NAME} (1 MB, from DJI, for D-Log M recordings)",
                          run=lambda: _need(luts.ensure_dji_lut(say), "DJI's LUT could not be downloaded")))

    if IS_MAC:
        b = brew()
        if missing["ffmpeg"] or missing["ffprobe"]:
            if b:
                steps.append(dict(key="ffmpeg", label="FFmpeg", action="brew install ffmpeg",
                                  run=lambda: subprocess.run([b, "install", "ffmpeg"], check=True)))
            else:
                steps.append(dict(key="ffmpeg", label="FFmpeg", action="manual",
                                  detail=HOMEBREW_HINT + "\n    then:  brew install ffmpeg"))
        if missing["colmap"]:
            if platform.machine() == "arm64":
                # COLMAP's own build in the tested version; Homebrew would install whatever is newest
                steps.append(_github("colmap", "COLMAP", "colmap/colmap", lambda a: pick(a, r"colmap-arm64-macos\.zip"),
                                     TOOLS_DIR / "colmap", ["colmap"]))
            elif b:
                steps.append(dict(key="colmap", label="COLMAP", action="brew install colmap",
                                  run=lambda: subprocess.run([b, "install", "colmap"], check=True)))
            else:
                steps.append(dict(key="colmap", label="COLMAP", action="manual",
                                  detail=HOMEBREW_HINT + "\n    then:  brew install colmap"))
        if missing["brush"]:
            steps.append(_github("brush", "Brush", "ArthurBrussee/brush",
                                 lambda a: pick(a, r"brush-app-aarch64-apple-darwin\.tar\.xz"
                                                if platform.machine() == "arm64" else r"brush-app-x86_64-apple-darwin\.tar\.xz"),
                                 BRUSH_MAC_DIR, ["brush_app"]))
        steps.append(dict(key="lichtfeld", label="LichtFeld Studio", action="skip",
                          detail="needs an NVIDIA GPU, not available on macOS. Brush is used instead."))
    elif IS_WIN:
        if missing["ffmpeg"] or missing["ffprobe"]:
            steps.append(_github("ffmpeg", "FFmpeg", "BtbN/FFmpeg-Builds", pick_ffmpeg_win,
                                 TOOLS_DIR / "ffmpeg", ["ffmpeg.exe"], also=("ffprobe", ["ffprobe.exe"])))
        if missing["colmap"]:
            nv = has_nvidia()
            name = "colmap-x64-windows-cuda.zip" if nv else "colmap-x64-windows-nocuda.zip"
            steps.append(_github("colmap", "COLMAP" + (" (CUDA, for your NVIDIA GPU)" if nv else " (no CUDA)"),
                                 "colmap/colmap", lambda a, n=name: pick(a, re.escape(n)),
                                 TOOLS_DIR / "colmap", ["COLMAP.bat", "colmap.exe"]))
        if missing["brush"]:
            steps.append(_github("brush", "Brush", "ArthurBrussee/brush",
                                 lambda a: pick(a, r"brush-app-x86_64-pc-windows-msvc\.zip"),
                                 TOOLS_DIR / "brush", ["brush_app.exe", "brush.exe"]))
        if not find_tool("lichtfeld"):
            steps.append(dict(key="lichtfeld", label="LichtFeld Studio", action="manual",
                              detail="optional. Get the Windows build from https://github.com/MrNeRF/LichtFeld-Studio "
                                     "(needs an NVIDIA GPU, driver 570+), then set its path under Programs."))
        from .gpu import OLD_GPU_COLMAP, nvidia_info, nvidia_usable_for_colmap, old_gpu_colmap, old_gpu_colmap_wanted
        usable, why = nvidia_usable_for_colmap()
        if old_gpu_colmap_wanted():
            if not old_gpu_colmap():
                steps.append(_github("colmap_cuda12", f"COLMAP {OLD_GPU_COLMAP} (CUDA 12, features and matching on your GPU)",
                                     "colmap/colmap", lambda a: pick(a, r"colmap-x64-windows-cuda\.zip"),
                                     OLD_GPU_DIR, ["colmap.exe"], tag=OLD_GPU_COLMAP, keep=False))
        elif not nvidia_info():
            steps.append(dict(key="driver", label="NVIDIA driver", action="skip",
                              detail="no NVIDIA GPU found. COLMAP runs on the CPU, train with Brush."))
        elif not usable:
            steps.append(dict(key="driver", label="NVIDIA GPU", action="skip",
                              detail=why + ". COLMAP is installed without CUDA and runs on the CPU."))
    else:
        steps.append(dict(key="linux", label="Linux", action="manual",
                          detail="install ffmpeg and colmap with your package manager; Brush from its GitHub releases."))
    return steps


def _need(value, message):
    if not value:
        raise RuntimeError(message)
    return value


HOMEBREW_HINT = ("Homebrew is not installed (it needs your password, so it is not done automatically).\n"
                 "    Install it from https://brew.sh :\n"
                 '    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')


def _github(key, label, repo, chooser, dest, exe_names, also=None, tag=None, keep=True):
    """- step that downloads, checks and unpacks a program from a GitHub release
    - COLMAP and Brush: the release this Roundworks was tested with (versions.TESTED), else the latest
    - tag: this release instead; keep=False: found by its folder, not saved as the program's path"""
    from .versions import TESTED
    step = dict(key=key, label=label, action="download", repo=repo)
    pinned = tag or TESTED.get(key, (None, None))[1]
    try:
        tag, assets = latest_assets(repo, pinned)
        asset = chooser(assets)
    except OSError as e:
        step.update(action="manual", detail=f"could not reach GitHub ({e}). Check the internet connection.")
        return step
    if not asset:
        step.update(action="manual", detail=f"no matching file in {repo} release {tag}. Install it by hand.")
        return step
    sha = expected_sha256(asset)
    step["detail"] = (f"{asset['name']} ({asset['size'] >> 20} MB, {repo} {tag}, "
                      + ("tested version, " if pinned else "")
                      + ("SHA-256 checked)" if sha else "no published checksum)"))

    def run():
        archive = TOOLS_DIR / asset["name"]
        say(f"  downloading {asset['browser_download_url']}")
        if not sha:
            say("    warning: GitHub publishes no checksum for this file; only its size is checked")
        download(asset["browser_download_url"], asset["size"], archive, sha)
        say("  unpacking …")
        unpack(archive, dest)
        exe = find_file(dest, exe_names)
        if not exe:
            raise RuntimeError(f"{label}: {', '.join(exe_names)} not found in the download")
        if not IS_WIN:
            exe.chmod(exe.stat().st_mode | 0o111)
        if keep:
            remember(key, exe)
        if also:
            other = find_file(dest, also[1])
            if other:
                remember(also[0], other)
        say(f"  installed: {exe}")

    step["run"] = run
    return step


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description="Install the programs Roundworks needs")
    ap.add_argument("--dry-run", action="store_true", help="show the plan, download nothing")
    ap.add_argument("--quiet-if-done", action="store_true", help="print nothing when everything is installed")
    a = ap.parse_args(argv)

    steps = plan()
    todo = [s for s in steps if s["action"] not in ("skip", "manual")]
    manual = [s for s in steps if s["action"] == "manual"]
    if not todo and not manual and a.quiet_if_done:
        return 0
    say("Roundworks – programs")
    for k in ("ffmpeg", "ffprobe", "colmap", "brush", "lichtfeld"):
        p = find_tool(k)
        if p:
            say(f"  ok        {k:<10} {p}")
    for s in steps:
        tag = {"download": "install", "manual": "by hand", "skip": "note"}.get(s["action"], "install")
        detail = s.get("detail") or s["action"]
        say(f"  {tag:<9} {s['label']}: {detail}")
    if a.dry_run or not todo:
        return 0 if not manual else 0

    say("")
    failed = 0
    for s in todo:
        say(f"Installing {s['label']} …")
        try:
            s["run"]()
        except (OSError, RuntimeError, subprocess.CalledProcessError, zipfile.BadZipFile, tarfile.TarError) as e:
            failed += 1
            say(f"  FAILED: {e}")
    say("")
    say("Done." if not failed else f"{failed} program(s) could not be installed; see above. The app still starts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
