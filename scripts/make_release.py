"""Build the release file roundworks-<version>.zip and, with --publish, the GitHub release.

    python scripts/make_release.py             build dist/roundworks-<version>.zip from HEAD
    python scripts/make_release.py --publish   also tag v<version>, push the tag and create the release

The version comes from osv2splat/__init__.py; the release notes are that version's section
of CHANGELOG.md. A version like 1.1.0-beta.1 is published from its beta/ branch as a GitHub
pre-release: the latest-release links, the zip download and install-mac.sh skip it.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def version():
    m = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+(?:-beta\.\d+)?)"', (ROOT / "osv2splat" / "__init__.py").read_text())
    if not m:
        sys.exit("No version in osv2splat/__init__.py")
    return m.group(1)


def notes(v):
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(v)}\b.*?\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        sys.exit(f"CHANGELOG.md has no section for {v}")
    return m.group(1).strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--publish", action="store_true", help="tag, push the tag and create the GitHub release")
    a = ap.parse_args(argv)

    v = version()
    if git("status", "--porcelain"):
        sys.exit("The working tree has uncommitted changes; commit them first.")
    body = notes(v)
    out = ROOT / "dist" / f"roundworks-{v}.zip"
    out.parent.mkdir(exist_ok=True)
    # the files as committed: with core.autocrlf on (Git for Windows) the zip got CRLF, and macOS
    # refuses a launcher whose first line ends in "bash\r" (1.0.0, 1.3.0 and 1.4.0 shipped so)
    git("-c", "core.autocrlf=false", "archive", "--format=zip", f"--prefix=roundworks-{v}/", "-o", str(out), "HEAD")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        crlf = [n for n in names if n.endswith((".sh", ".command")) and b"\r" in z.read(n)]
    if f"roundworks-{v}/osv2splat/__init__.py" not in names:
        sys.exit("The zip does not contain osv2splat/__init__.py")
    if crlf:
        sys.exit("Windows line endings in shell scripts, macOS cannot run them: " + ", ".join(crlf))
    print(f"Built {out.relative_to(ROOT)} ({out.stat().st_size >> 10} KB, {len(names)} entries) from {git('rev-parse', '--short', 'HEAD')}")

    if not a.publish:
        print("Release notes:\n\n" + body)
        return
    # betas: pre-release from a beta/ branch, never shown as the latest release;
    # finished versions: from main only
    beta = "-beta." in v
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if beta and not branch.startswith("beta/"):
        sys.exit("Publish a beta version from its beta/ branch.")
    if not beta and branch != "main":
        sys.exit("Publish from main only.")
    tag = f"v{v}"
    git("tag", "-a", tag, "-m", f"Roundworks {v}")
    git("push", "origin", tag)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(body)
    subprocess.run(["gh", "release", "create", tag, str(out), "--title", f"Roundworks {v}",
                    "--notes-file", f.name, "--verify-tag",
                    *(["--prerelease", "--latest=false"] if beta else [])], cwd=ROOT, check=True)
    Path(f.name).unlink()
    print(f"Published {tag}" + (" as a pre-release." if beta else "."))


if __name__ == "__main__":
    main()
