"""Colour choices and DJI's LUT.

- dji: D-Log M converted with DJI's LUT (default); normal: normal profile, no conversion;
  dlog: D-Log M kept flat; custom: own .cube file
- DJI's LUT is downloaded from DJI on first use (no licence to pass it on) and checked
- curve tells the brightness correction how pixels encode light: "dlog" or "gamma"
"""
from __future__ import annotations

import hashlib
import os
import urllib.request
from pathlib import Path

from .tools import CONFIG_DIR, IS_WIN

DJI_LUT_URL = ("https://terra-1-g.djicdn.com/851d20f7b9f64838a34cd02351370894/OQ101%20LUT/"
               "DJI%20Osmo%20360%20D-Log%20M%20to%20Rec.709%20V1.cube")
DJI_LUT_NAME = "DJI Osmo 360 D-Log M to Rec.709 V1.cube"
# checksum of the file as DJI published it (checked 2026-12-03); any other file is refused
DJI_LUT_SHA256 = "b18162854ab47702068410c33afa98a8cb6eef159fc5a04ce0e65fad0fd8947e"
LUT_DIR = ((Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "OSV2Splat" / "tools" / "lut")
           if IS_WIN else CONFIG_DIR / "tools" / "lut")

COLOURS = {
    "dji": "D-Log M → Rec.709 (DJI LUT)",
    "normal": "Normal colours (no conversion)",
    "dlog": "D-Log M, keep flat",
    "custom": "Own .cube file",
}


def dji_lut_path() -> Path:
    """- where DJI's LUT is stored"""
    return LUT_DIR / DJI_LUT_NAME


def dji_lut_available() -> bool:
    """- True once DJI's LUT has been downloaded"""
    p = dji_lut_path()
    return p.is_file() and p.stat().st_size > 100_000


def ensure_dji_lut(log=print) -> Path | None:
    """- path of DJI's LUT, downloaded once and checked; None if not possible"""
    if dji_lut_available():
        return dji_lut_path()
    p = dji_lut_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_suffix(".part")
    try:
        log(f"Downloading DJI's Osmo 360 D-Log M to Rec.709 LUT from {DJI_LUT_URL.split('/')[2]} …")
        req = urllib.request.Request(DJI_LUT_URL, headers={"User-Agent": "Roundworks"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            f.write(r.read())
        data = part.read_bytes()
        if hashlib.sha256(data).hexdigest() != DJI_LUT_SHA256:
            raise OSError("the downloaded file is not the expected LUT (checksum differs); "
                          "DJI may have changed it. Choose your own .cube under Colour profile instead")
        os.replace(part, p)
        return p
    except OSError as e:
        part.unlink(missing_ok=True)
        log(f"Could not download DJI's LUT ({e}). Continuing without colour conversion.")
        return None


def resolve(opts: dict, log=print):
    """- (LUT path or None, curve) for the run's colour choice"""
    colour = opts.get("colour")
    if colour is None:  # projects/options from before the colour choice: a path in "lut" means a LUT
        colour = "custom" if opts.get("lut") else "dlog"
    if colour == "dji":
        p = ensure_dji_lut(log)
        return (str(p), "gamma") if p else (None, "dlog")
    if colour == "custom" and opts.get("lut"):
        return opts["lut"], "gamma"
    if colour == "normal":
        return None, "gamma"
    return None, "dlog"
