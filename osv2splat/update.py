"""Update Roundworks from a release zip chosen in the app.

- the zip is the release file roundworks-<version>.zip: one folder roundworks-<version>/ with
  osv2splat/__init__.py inside; anything else (paths leaving the folder, links, huge sizes) is refused
- before anything is replaced, the files the update touches and the whole osv2splat/ folder are
  copied to .update/backup-<old version>/
- files are replaced one by one (written next to the target, then renamed over it); code files
  the new version no longer has are deleted; .venv, settings and projects are not touched
- if requirements.txt changed, the Python packages are installed again
- the server then exits with RESTART, and the supervisor in server.main starts the new version;
  if that exits with an error within START_GRACE seconds, the backup is put back and the old
  version starts again
"""
from __future__ import annotations

import json
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".update"
UPLOAD = STATE / "upload.zip"
PENDING = STATE / "pending.json"
LAST = STATE / "last.json"
RESTART = 3                 # exit code that asks the supervisor for a restart
START_GRACE = 30            # seconds a new version must keep running before the backup is dropped
MAX_ZIP = 100 << 20         # the release zip is under 1 MB
MAX_UNPACKED = 300 << 20
VERSION_RE = re.compile(r'__version__\s*=\s*"(\d+\.\d+\.\d+(?:-beta\.\d+)?)"')
KEEP = {".venv", ".update", ".git", "dist"}   # never touched by an update


def version_key(v: str):
    """- '1.1.0-beta.5' < '1.1.0' < '1.1.1' as tuples"""
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?", v or "")
    if not m:
        return (0, 0, 0, 0)
    a, b, c, beta = m.groups()
    return (int(a), int(b), int(c), int(beta) if beta else 10**6)


def _entries(z: zipfile.ZipFile):
    """- (top folder, [(member, path inside the folder)]) or ValueError with a plain reason"""
    tops, files, total = set(), [], 0
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p]
        if not parts or name.startswith("/") or ".." in parts or ":" in parts[0]:
            raise ValueError(f"The zip contains a path that leaves its folder: {info.filename}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise ValueError(f"The zip contains a link, which a Roundworks release never has: {info.filename}")
        tops.add(parts[0])
        total += info.file_size
        if not info.is_dir() and len(parts) > 1:
            files.append((info, "/".join(parts[1:])))
    if len(tops) != 1:
        raise ValueError("This is not a Roundworks release zip (it should hold one folder roundworks-<version>).")
    if total > MAX_UNPACKED:
        raise ValueError("The zip is far larger than a Roundworks release.")
    return tops.pop(), files


def inspect(path: Path = UPLOAD) -> dict:
    """- what the zip would install: version, whether it is newer, how many files"""
    try:
        with zipfile.ZipFile(path) as z:
            top, files = _entries(z)
            init = next((m for m, rel in files if rel == "osv2splat/__init__.py"), None)
            if init is None:
                raise ValueError("This is not a Roundworks release zip (no osv2splat/__init__.py inside).")
            m = VERSION_RE.search(z.read(init).decode("utf-8", "replace"))
    except zipfile.BadZipFile:
        raise ValueError("This file is not a zip, or it is damaged.") from None
    if not m:
        raise ValueError("The zip has no readable version number.")
    new = m.group(1)
    return {"version": new, "current": __version__, "folder": top, "files": len(files),
            "newer": version_key(new) > version_key(__version__),
            "same": version_key(new) == version_key(__version__)}


def save_upload(read, length: int) -> dict:
    """- store the uploaded bytes as .update/upload.zip and inspect them"""
    if not 0 < length <= MAX_ZIP:
        raise ValueError("The file is empty or far larger than a Roundworks release.")
    STATE.mkdir(exist_ok=True)
    tmp = UPLOAD.with_suffix(".part")
    with open(tmp, "wb") as f:
        left = length
        while left:
            chunk = read(min(left, 1 << 20))
            if not chunk:
                raise ValueError("The upload was cut off.")
            f.write(chunk)
            left -= len(chunk)
    tmp.replace(UPLOAD)
    try:
        return inspect(UPLOAD)
    except ValueError:
        UPLOAD.unlink(missing_ok=True)
        raise


def _write(target: Path, data: bytes, mode: int):
    """- replace one file: write next to it, then rename over it (a running script keeps its old copy)"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".new")
    tmp.write_bytes(data)
    if mode & 0o111:
        tmp.chmod(tmp.stat().st_mode | 0o111)
    tmp.replace(target)


def apply(log=print) -> dict:
    """- install the uploaded zip over this installation; the caller restarts the server"""
    info = inspect(UPLOAD)
    backup = STATE / f"backup-{__version__}"
    for old in STATE.glob("backup-*"):   # only the version just replaced is kept
        shutil.rmtree(old, ignore_errors=True)
    with zipfile.ZipFile(UPLOAD) as z:
        _, files = _entries(z)
        new = {rel: (m, (m.external_attr >> 16) & 0o777) for m, rel in files}
        # backup: every file the update writes or deletes
        old_code = [p.relative_to(ROOT).as_posix() for p in (ROOT / "osv2splat").rglob("*")
                    if p.is_file() and "__pycache__" not in p.parts]
        for rel in set(new) | set(old_code):
            src = ROOT / rel
            if src.is_file():
                dst = backup / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        req_before = (ROOT / "requirements.txt").read_bytes() if (ROOT / "requirements.txt").exists() else b""
        changed = 0
        for rel, (m, mode) in new.items():
            if rel.split("/")[0] in KEEP:
                continue
            data = z.read(m)
            target = ROOT / rel
            if target.is_file() and target.read_bytes() == data:
                continue
            _write(target, data, mode)
            changed += 1
    removed = 0
    for rel in old_code:
        if rel not in new:
            (ROOT / rel).unlink(missing_ok=True)
            removed += 1
    log(f"Update: {changed} files replaced, {removed} removed; backup in {backup.relative_to(ROOT)}.")
    if (ROOT / "requirements.txt").read_bytes() != req_before:
        log("Update: installing the Python packages the new version needs …")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "-r", str(ROOT / "requirements.txt")],
                       check=True)
    PENDING.write_text(json.dumps({"from": __version__, "to": info["version"], "backup": backup.name,
                                   "time": time.time()}))
    UPLOAD.unlink(missing_ok=True)
    return {"from": __version__, "to": info["version"], "changed": changed, "removed": removed}


def roll_back(log=print) -> bool:
    """- put the backup of a failed update back; True if there was one"""
    if not PENDING.exists():
        return False
    p = json.loads(PENDING.read_text())
    backup = STATE / p["backup"]
    if not backup.is_dir():
        PENDING.unlink(missing_ok=True)
        return False
    # code files the failed version brought along would shadow nothing, but remove them for a clean state
    kept = {f.relative_to(backup).as_posix() for f in backup.rglob("*") if f.is_file()}
    for f in (ROOT / "osv2splat").rglob("*"):
        rel = f.relative_to(ROOT).as_posix()
        if f.is_file() and "__pycache__" not in f.parts and rel not in kept:
            f.unlink()
    for rel in kept:
        _write(ROOT / rel, (backup / rel).read_bytes(), (backup / rel).stat().st_mode)
    PENDING.unlink(missing_ok=True)
    LAST.write_text(json.dumps({"result": "rolled back", "from": p["from"], "to": p["to"]}))
    log(f"Update to {p['to']} did not start; {p['from']} was put back.")
    return True


def confirm():
    """- the new version has been running for START_GRACE seconds: the update stands"""
    if PENDING.exists():
        p = json.loads(PENDING.read_text())
        PENDING.unlink(missing_ok=True)
        LAST.write_text(json.dumps({"result": "updated", "from": p["from"], "to": p["to"]}))


def last_result() -> dict | None:
    """- what the last update did, for the app to say once"""
    try:
        return json.loads(LAST.read_text())
    except (OSError, ValueError):
        return None


def supervise(argv, env, log=print) -> int:
    """Run the server as a child process and restart it after an update.
    - exit code RESTART: start again (the new version)
    - another non-zero exit within START_GRACE seconds after an update: roll back, start again
    - Ctrl+C or a normal exit: stop"""
    import signal
    proc = None

    def stop(*_):   # closing or killing the supervisor must not leave the server behind
        if proc and proc.poll() is None:
            proc.terminate()
        sys.exit(0)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    first = True
    while True:
        child_env = dict(env, ROUNDWORKS_CHILD="1")
        if not first:
            child_env["OSV2SPLAT_NO_BROWSER"] = "1"
        started = time.time()
        proc = subprocess.Popen([sys.executable, "-m", "osv2splat.server", *argv], env=child_env, cwd=str(ROOT))
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            try:
                code = proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                proc.kill()
            return 0
        first = False
        if code == RESTART:
            continue
        if code != 0 and PENDING.exists() and time.time() - started < START_GRACE:
            if roll_back(log):
                continue
        return code
