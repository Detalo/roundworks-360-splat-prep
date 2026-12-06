"""COLMAP's vocabulary tree for the loop search (Matching → Video pairs + loop search).

- the tree turns each image into "visual words", so COLMAP can find the images that look alike,
  wherever they are in the video: a place walked past twice, or what the back lens saw earlier
- the file is COLMAP's own (FAISS, Flickr 100K, 256K words, SIFT), downloaded once from COLMAP's
  GitHub release and checked against the checksum COLMAP itself names for it
"""
from __future__ import annotations

import hashlib
import os
import urllib.request
from pathlib import Path

from .tools import CONFIG_DIR, IS_WIN

VOCAB_URL = ("https://github.com/colmap/colmap/releases/download/3.11.1/"
             "vocab_tree_faiss_flickr100K_words256K.bin")
VOCAB_NAME = "vocab_tree_faiss_flickr100K_words256K.bin"
VOCAB_SHA256 = "96ca8ec8ea60b1f73465aaf2c401fd3b3ca75cdba2d3c50d6a2f6f760f275ddc"   # as in COLMAP's source
VOCAB_SIZE = 72_412_636
VOCAB_DIR = ((Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "OSV2Splat" / "tools" / "vocab")
             if IS_WIN else CONFIG_DIR / "tools" / "vocab")


def vocab_path() -> Path:
    return VOCAB_DIR / VOCAB_NAME


def available() -> bool:
    p = vocab_path()
    return p.is_file() and p.stat().st_size == VOCAB_SIZE


def ensure(log=print) -> Path:
    """- path of the vocabulary tree, downloaded once and checked; raises RuntimeError if not possible"""
    if available():
        return vocab_path()
    p = vocab_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_suffix(".part")
    h = hashlib.sha256()
    try:
        log(f"Downloading COLMAP's vocabulary tree for the loop search (72 MB, once) from {VOCAB_URL.split('/')[2]} …")
        req = urllib.request.Request(VOCAB_URL, headers={"User-Agent": "Roundworks"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != VOCAB_SHA256:
            raise OSError("the downloaded file is not COLMAP's vocabulary tree (checksum differs)")
        os.replace(part, p)
        return p
    except OSError as e:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Could not download the vocabulary tree for the loop search ({e}). "
                           "Choose Video pairs under Matching, or try again when online.") from e
