"""Pose check after COLMAP: frames that do not fit the camera path.

- the camera path is followed in recording order; a step much faster than the steps around it
  is a jump (speed per second, so uneven frame spacing does not count)
- one frame off the path, out and back again: placed again on its own against the fixed model
  (image_deleter + image_registrator, about a second); still off -> removed
- a jump after which the path goes on normally is a break between two parts of the model:
  the smaller part is removed, if it is at most a third of the frames, else only a warning
- never two neighbouring frames removed as single outliers, at most 10 % of the frames
- removed images and masks move to images_removed/, the reasons to removed_frames.txt;
  the next COLMAP run puts them back first

Command line, for projects made before the check existed:
    python -m osv2splat.posecheck PROJECT [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import threading
from pathlib import Path

import numpy as np

from .colmap_run import _rotmat, count_points, read_images_bin, run_cmd
from .tools import tool_env, tool_path

MIN_CHECK_FRAMES = 8     # fewer frames say nothing about what a normal step is
JUMP = 3.0               # a step faster than this many times the steps around it is a jump
WINDOW = 4               # steps on either side that set the local speed
MAX_OUTLIERS = 0.10      # at most this share of the frames is removed as single outliers
MAX_BREAK_PART = 1 / 3   # a part cut off by a break is removed only up to this share
REMOVED = "images_removed"
FRAME_RE = re.compile(r"_(f\d{5})\.jpg$")


def frame_key(name: str) -> str | None:
    """- 'L0_C/L0_C_f00007.jpg' -> 'f00007'"""
    m = FRAME_RE.search(name)
    return m.group(1) if m else None


def frame_path(model: Path, times: dict):
    """- registered frames in recording order: (keys, times, centres)
    - a frame's centre is the mean of its views' centres (equal with a fixed rig)"""
    groups = {}
    for name, (q, t) in read_images_bin(model / "images.bin").items():
        key = frame_key(name)
        if key is None:
            continue
        R = _rotmat(q)
        groups.setdefault(key, []).append(-R.T @ np.array(t))
    keys = sorted(groups, key=lambda k: (times.get(k, int(k[1:])), k))
    return (keys, np.array([float(times.get(k, int(k[1:]))) for k in keys]),
            np.array([np.mean(groups[k], axis=0) for k in keys]).reshape(-1, 3))


def find_problems(t, C):
    """Single outliers and breaks on a camera path.
    - t: times in seconds (ascending), C: camera centres, both in recording order
    - returns (outliers, breaks): frame positions off the path, step positions i (between frame i and i+1)
    """
    n = len(C)
    if n < MIN_CHECK_FRAMES:
        return [], []
    dt = np.maximum(np.diff(t), 1e-3)
    speed = np.linalg.norm(np.diff(C, axis=0), axis=1) / dt
    floor = 0.25 * float(np.median(speed))  # standing still must not turn every small step into a jump

    def limit(i):
        # a jump is faster than the steps before it AND after it; a change of pace matches one side
        sides = [s for s in (speed[max(0, i - WINDOW):i], speed[i + 1:i + 1 + WINDOW]) if len(s)]
        return JUMP * max([float(np.median(s)) for s in sides] + [floor])

    jump = [speed[i] > limit(i) for i in range(n - 1)]
    outliers = []
    for k in range(1, n - 1):
        if jump[k - 1] and jump[k]:
            bridge = np.linalg.norm(C[k + 1] - C[k - 1]) / max(t[k + 1] - t[k - 1], 1e-3)
            if bridge <= JUMP * max(float(np.median(speed)), floor):
                outliers.append(k)
    used = {k - 1 for k in outliers} | set(outliers)
    breaks = [i for i in range(n - 1) if jump[i] and i not in used]
    return outliers, breaks


def parts(n, breaks):
    """- frame ranges between breaks, largest first"""
    edges = [0, *[b + 1 for b in breaks], n]
    return sorted((range(a, b) for a, b in zip(edges, edges[1:]) if b > a), key=len, reverse=True)


class PoseCheck:
    """- runs the check on one model and keeps track of what it did"""

    def __init__(self, project: Path, db: Path, log, cancel):
        self.project = project
        self.db = db
        self.log = log
        self.cancel = cancel
        self.colmap, self.env = tool_env("colmap", tool_path("colmap"))
        self.work = project / "colmap" / "posecheck"
        meta = json.loads((project / "colmap" / "views.json").read_text())
        self.times = {f"f{f['index']:05d}": f.get("time", f["index"]) for f in meta.get("frames", [])}
        self.removed = {}   # frame key -> reason
        self.replaced = []  # frame keys placed again successfully
        self.warning = None
        self.step = 0

    def _colmap(self, *args):
        run_cmd([self.colmap, *args], self.log, self.cancel, env=self.env)

    def _out(self, label):
        self.step += 1
        d = self.work / f"{self.step}_{label}"
        d.mkdir(parents=True)
        return d

    def _delete(self, model: Path, keys, label) -> Path:
        """- a copy of the model without every image of these frames"""
        names = [n for n in read_images_bin(model / "images.bin") if frame_key(n) in set(keys)]
        lst = self.work / f"{label}.txt"
        lst.write_text("\n".join(names) + "\n")
        out = self._out(label)
        self._colmap("image_deleter", "--input_path", model, "--output_path", out, "--image_names_path", lst)
        return out

    def _register(self, model: Path) -> Path | None:
        """- unregistered frames placed against the fixed model; None if COLMAP fails"""
        out = self._out("placed")
        try:
            self._colmap("image_registrator", "--database_path", self.db, "--input_path", model, "--output_path", out,
                         "--Mapper.ba_refine_focal_length", "0", "--Mapper.ba_refine_extra_params", "0",
                         "--Mapper.ba_refine_principal_point", "0", "--Mapper.ba_refine_sensor_from_rig", "0")
        except RuntimeError as e:
            self.log(f"Placing frames again failed: {str(e).splitlines()[0]}")
            return None
        return out if (out / "images.bin").exists() else None

    def _when(self, key):
        return f"{key} ({self.times[key]:g} s)" if key in self.times else key

    def run(self, model: Path) -> Path:
        """- checked model (model itself if nothing changed)"""
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True)
        keys, t, C = frame_path(model, self.times)
        if len(keys) < MIN_CHECK_FRAMES:
            self.log(f"Pose check skipped: {len(keys)} frames are too few to tell a normal step "
                     f"(needs {MIN_CHECK_FRAMES}).")
            return model
        outliers, breaks = find_problems(t, C)
        if not outliers and not breaks:
            self.log(f"Pose check: all {len(keys)} frames follow the camera path.")
            return model

        # 1) single outliers: place again, remove if still off
        if outliers:
            names = ", ".join(self._when(keys[k]) for k in outliers)
            neighbours = any(b - a == 1 for a, b in zip(outliers, outliers[1:]))
            if len(outliers) > max(1, int(MAX_OUTLIERS * len(keys))) or neighbours:
                self.warning = (f"{len(outliers)} frames do not fit the camera path ({names}). They were kept: "
                                "this many, or neighbouring ones, usually mean the whole model is unreliable.")
                self.log("Pose check: " + self.warning)
            else:
                self.log(f"Pose check: {len(outliers)} frame(s) off the camera path, placing them again: {names}")
                off = [keys[k] for k in outliers]
                placed = self._register(self._delete(model, off, "outliers"))
                if placed is None:
                    model = self._delete(model, off, "removed")
                    for k in off:
                        self.removed[k] = "off the camera path; could not be placed again"
                else:
                    keys2, t2, C2 = frame_path(placed, self.times)
                    out2, _ = find_problems(t2, C2)
                    still = {keys2[k] for k in out2}
                    bad = [k for k in off if k not in keys2 or k in still]
                    bad += [k for k in still if k not in off and k not in keys]  # newly placed, also off
                    model = self._delete(placed, bad, "removed") if bad else placed
                    for k in bad:
                        self.removed[k] = "off the camera path, again after placing it once more"
                    self.replaced = [k for k in off if k not in bad]
                    if self.replaced:
                        self.log("Placed again and now on the path: "
                                 + ", ".join(self._when(k) for k in self.replaced))

        # 2) breaks: keep the largest part
        keys, t, C = frame_path(model, self.times)
        _, breaks = find_problems(t, C)
        if breaks:
            ps = parts(len(keys), breaks)
            cut = [keys[i] for p in ps[1:] for i in p]
            where = ", ".join(f"between {keys[i]} and {keys[i + 1]}" for i in breaks)
            if len(cut) > MAX_BREAK_PART * len(keys):
                msg = (f"The camera path breaks {where}; the parts are {', '.join(str(len(p)) for p in ps)} frames "
                       "long. Nothing was removed because the smaller part is too large. Try more frames per "
                       "second or a shorter time range.")
                self.warning = (self.warning + " " if self.warning else "") + msg
                self.log("Pose check: " + msg)
            else:
                self.log(f"Pose check: the camera path breaks {where}. Keeping the largest part "
                         f"({len(ps[0])} frames), removing {len(cut)}.")
                model = self._delete(model, cut, "break")
                for k in cut:
                    self.removed[k] = "in a smaller part of the model, cut off by a jump in the camera path"
        return model

    def move_removed(self):
        """- images and masks of removed frames -> images_removed/, with removed_frames.txt"""
        if not self.removed:
            return
        dst = self.project / REMOVED
        for key in self.removed:
            for d in ("images", "masks"):
                for src in (self.project / d).rglob(f"*_{key}.*"):
                    target = dst / src.relative_to(self.project)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(target))
        lines = [f"{self._when(k)}: {r}" for k, r in sorted(self.removed.items())]
        (dst / "removed_frames.txt").write_text(
            "Frames the pose check removed from the model. Their images and masks are in this folder;\n"
            "running COLMAP again puts them back first.\n\n" + "\n".join(lines) + "\n")

    def summary(self) -> str:
        parts_ = []
        if self.replaced:
            parts_.append(f"{len(self.replaced)} frame(s) placed again")
        if self.removed:
            parts_.append(f"{len(self.removed)} frame(s) removed ({REMOVED}/removed_frames.txt)")
        return "; ".join(parts_)


def restore_removed(project: Path, log=print) -> int:
    """- move images and masks from images_removed/ back; returns how many files"""
    src = project / REMOVED
    if not src.is_dir():
        return 0
    n = 0
    for f in src.rglob("*"):
        if f.is_file() and f.name != "removed_frames.txt":
            target = project / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(target))
            n += 1
    shutil.rmtree(src)
    if n:
        log(f"Put back {n} files from {REMOVED}/ that an earlier pose check had removed.")
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the camera path of a Roundworks project and remove frames "
                                             "that do not fit (writes sparse/0 again).")
    ap.add_argument("project")
    ap.add_argument("--dry-run", action="store_true", help="Only report, change nothing")
    a = ap.parse_args(argv)
    project = Path(a.project)
    model = project / "sparse" / "0"
    db = project / "colmap" / "database.db"
    for p in (model / "images.bin", db, project / "colmap" / "views.json"):
        if not p.exists():
            print(f"Missing {p}: run the COLMAP stage of Roundworks on this project first.", file=sys.stderr)
            return 1
    if (project / REMOVED).exists():
        print(f"{REMOVED}/ exists already: this project was checked before. Run COLMAP again to start over.",
              file=sys.stderr)
        return 1
    if a.dry_run:
        times = {f"f{f['index']:05d}": f.get("time", f["index"])
                 for f in json.loads((project / "colmap" / "views.json").read_text()).get("frames", [])}
        keys, t, C = frame_path(model, times)
        outliers, breaks = find_problems(t, C)
        print(f"{len(keys)} frames registered.")
        print("Off the path:", ", ".join(keys[k] for k in outliers) or "none")
        print("Breaks:", ", ".join(f"{keys[i]} | {keys[i + 1]}" for i in breaks) or "none")
        return 0
    check = PoseCheck(project, db, lambda m, verbose=False: None if verbose else print(m), threading.Event())
    result = check.run(model)
    if result != model:
        tmp = project / "sparse" / "0_checked"
        shutil.copytree(result, tmp)
        shutil.rmtree(model)
        tmp.rename(model)
        check.move_removed()
        try:
            run_cmd([check.colmap, "model_converter", "--input_path", model, "--output_path",
                     project / "points3D.ply", "--output_type", "PLY"], check.log, check.cancel, env=check.env)
        except RuntimeError as e:
            print(f"Skipped PLY export: {e}")
    shutil.rmtree(check.work, ignore_errors=True)
    print(f"Model: {len(read_images_bin(model / 'images.bin'))} images, {count_points(model / 'points3D.bin')} points."
          + (f" {check.summary()}." if check.summary() else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
