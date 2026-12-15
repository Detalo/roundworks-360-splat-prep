"""COLMAP: features -> rig -> matching -> mapping -> sparse/0.

- all views of one frame form a rig: known rotations, zero translation
  (the small lens offset may be refined); far more robust than single photos
- own pair list from the view directions instead of COLMAP's sequential matcher
- GPU steps fall back to the CPU; global mapper falls back to the incremental one
- refined rig is checked and solved again fixed if implausible
- frames off the camera path are placed again or removed (posecheck.py)
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import struct
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from . import geometry as g, timing
from .extract import MIN_FRAMES, Cancelled
from .gpu import OLD_GPU_COLMAP, colmap_gpu, old_gpu_colmap
from .tools import tool_env, tool_path, utf8

PROGRESS_RE = re.compile(r"\[(\d+)/(\d+)\]")
REG_RE = re.compile(r"num_reg_(?:frames|images)\s*=\s*(\d+)")


def run_cmd(cmd, log, cancel, on_line=None, cwd=None, env=None):
    """- run a COLMAP step, stream its output to the log, stop on cancel
    - failure: RuntimeError with COLMAP's own error lines"""
    log("$ " + " ".join(str(c) for c in cmd))
    proc = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=cwd, env=env, bufsize=1, **utf8())
    tail = []
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            tail = (tail + [line])[-30:]
            if on_line:
                on_line(line)
            log(line, verbose=True)
            if cancel.is_set():
                proc.kill()
                raise Cancelled()
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} {cmd[1]} failed ({describe_exit(proc.returncode)}):\n"
                           + "\n".join(error_lines(tail)))


def describe_exit(code: int) -> str:
    """- readable exit code; Windows crashes come as NTSTATUS codes, shown in hex with a hint"""
    known = {0xC0000409: "crashed: an internal check in COLMAP failed",
             0xC0000005: "crashed: access violation",
             0xC0000135: "could not start: a DLL is missing",
             0xC000007B: "could not start: 32/64-bit or DLL mismatch"}
    u = code & 0xFFFFFFFF
    if u in known:
        return f"exit code 0x{u:08X}, {known[u]}"
    if code < 0:
        return f"killed by signal {-code}"
    return f"exit code {code}"


def error_lines(tail):
    """- COLMAP's error lines (glog E/F, "Check failed", exceptions), else the last lines"""
    keys = ("Check failed", "Error", "error:", "exception", "Exception", "what()")
    errs = [l for l in tail if l[:1] in ("E", "F") and l[1:5].isdigit() or any(k in l for k in keys)]
    return (errs or tail)[-8:]


def rig_config(views_meta, sep="/", unique=True):
    """- rig.json for rig_configurator: L0_C is the reference, the others by rotation"""
    views = [g.view_from_meta(v) for v in views_meta]
    ref = next((v for v in views if v.name == "L0_C"), views[0])
    R_ref = ref.R_view_from_rig()
    cams = []
    for v in views:
        f = v.focal
        c = v.size / 2
        cam = {"image_prefix": f"{v.name}{sep}{v.name + '_' if unique else ''}", "camera_model_name": "PINHOLE",
               "camera_params": [f, f, c, c]}
        if v is ref:
            cam["ref_sensor"] = True
        else:
            R = v.R_view_from_rig() @ R_ref.T     # cam_from_ref
            cam["cam_from_rig_rotation"] = g.quat_wxyz(R)
            cam["cam_from_rig_translation"] = [0.0, 0.0, 0.0]
        cams.append(cam)
    return [{"cameras": cams}]


def make_pairs(meta, overlap=8, sep="/", unique=True):
    """Image pairs to match, from the known view directions.
    - same or next frame: views whose axes are less than 80° apart
    - 2..overlap frames apart: the same view only
    - 2^k frames apart (long range, closes loops): the same view only
    - skips pairs that cannot overlap (front vs back), most of the matching time
    """
    views = [g.view_from_meta(v) for v in meta["views"]]
    axes = np.array([v.R_rig_from_view() @ np.array([0.0, 0.0, 1.0]) for v in views])
    ang = np.degrees(np.arccos(np.clip(axes @ axes.T, -1, 1)))
    frames = sorted(f["index"] for f in meta["frames"]) or list(range(1, meta["count"] + 1))
    pre = [f"{v.name}{sep}{v.name + '_' if unique else ''}" for v in views]
    name = lambda vi, fi: f"{pre[vi]}f{fi:05d}.jpg"  # noqa: E731
    pairs = set()
    n = len(frames)
    nv = len(views)
    long_range = {2 ** k for k in range(1, 16) if 2 ** k > overlap}
    for a in range(n):
        for d in [0, 1, *range(2, overlap + 1), *sorted(long_range)]:
            b = a + d
            if b >= n:
                continue
            lim = 80 if d <= 1 else 0.5
            for i in range(nv):
                for j in range(nv):
                    if d == 0 and j <= i:
                        continue
                    if ang[i, j] < lim:
                        pairs.add((name(i, frames[a]), name(j, frames[b])))
    return sorted(pairs)


def count_pairs(views, n, overlap=8):
    """- how many pairs make_pairs gives for n frames, without listing them (for the time estimate)"""
    if n < 1 or not views:
        return 0
    axes = np.array([v.R_rig_from_view() @ np.array([0.0, 0.0, 1.0]) for v in views])
    near = np.degrees(np.arccos(np.clip(axes @ axes.T, -1, 1))) < 80
    same = len(views)
    total = n * int(np.triu(near, 1).sum()) + max(0, n - 1) * int(near.sum())
    for d in [*range(2, overlap + 1), *(2 ** k for k in range(1, 16) if 2 ** k > overlap)]:
        total += max(0, n - d) * same
    return total


def match_estimate(views, n, video=False, overlap=8):
    """- image pairs each matching option compares; matching time grows with these"""
    images = n * len(views)
    fast = images * 10 if video else count_pairs(views, n, overlap)
    loop = fast + int(images * min(LOOP_NEIGHBOURS, max(0, images - 1)) * LOOP_NEW_SHARE)
    return {"sequential": fast, "loop": min(loop, images * (images - 1) // 2), "exhaustive": images * (images - 1) // 2}


LOOP_NEIGHBOURS = 50       # loop search: images each image is compared with; ~2/3 become new pairs
LOOP_NEW_SHARE = 0.55      # measured: 390 images, 50 neighbours -> 28 new pairs per image
RIG_MIN_FRAMES = 15        # below this the rig is kept fixed; refining needs enough frames
RIG_MAX_OFFSET = 0.5       # lens offset may be at most half the median step between frames
RIG_MAX_ROT_DEG = 1.5      # refined view rotations may differ at most this much from the calibration
MIN_MOTION = 0.3           # camera path / distance to the scene below this: warn


def _rotmat(q):
    """- quaternion [w, x, y, z] -> rotation matrix"""
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def read_points_xyz(path: Path):
    """- 3D point positions from COLMAP's points3D.bin"""
    xyz = []
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        for _ in range(n):
            f.read(8)
            xyz.append(struct.unpack("<3d", f.read(24)))
            f.read(11)
            tl = struct.unpack("<Q", f.read(8))[0]
            f.seek(tl * 8, 1)
    return np.array(xyz) if xyz else np.zeros((0, 3))


def analyze_model(model: Path, views_meta):
    """Rig sanity and camera motion of a model.
    - rig_rot_deg: largest turn of a view against the calibrated rig
    - lens_offset_steps: largest view-centre offset in a frame, in median frame steps
    - motion: camera path length / median distance of the points
    """
    ims = read_images_bin(model / "images.bin")
    views = {v["name"]: g.view_from_meta(v) for v in views_meta}
    ref = "L0_C" if "L0_C" in views else next(iter(views))
    frames = {}
    for name, (q, t) in ims.items():
        view, fname = re.split(r"[\\/]", name, maxsplit=1)
        frames.setdefault(fname.split("_")[-1], {})[view] = (_rotmat(q), np.array(t))
    rot, offset, centres = [0.0], [0.0], []
    for key in sorted(frames):
        fr = frames[key]
        if ref not in fr:
            continue
        Rc, tc = fr[ref]
        cc = -Rc.T @ tc
        centres.append(cc)
        for n, (Ri, ti) in fr.items():
            if n not in views:
                continue
            exp = views[n].R_view_from_rig() @ views[ref].R_view_from_rig().T
            rot.append(float(np.degrees(np.arccos(np.clip((np.trace((Ri @ Rc.T) @ exp.T) - 1) / 2, -1, 1)))))
            offset.append(float(np.linalg.norm(-Ri.T @ ti - cc)))
    res = {"rig_rot_deg": max(rot), "lens_offset_steps": 0.0, "motion": None}
    if len(centres) > 1:
        C = np.array(centres)
        steps = np.linalg.norm(np.diff(C, axis=0), axis=1)
        med = float(np.median(steps))
        res["lens_offset_steps"] = max(offset) / med if med > 0 else float("inf")
        X = read_points_xyz(model / "points3D.bin")
        if len(X):
            depth = float(np.median(np.linalg.norm(X - C.mean(0), axis=1)))
            res["motion"] = float(steps.sum() / depth) if depth > 0 else None
    return res


def normalise_names(db: Path) -> int:
    """- backslashes in image names -> forward slashes; returns how many changed"""
    con = sqlite3.connect(str(db))
    try:
        n = con.execute("SELECT COUNT(*) FROM images WHERE instr(name, char(92)) > 0").fetchone()[0]
        if n:
            con.execute("UPDATE images SET name = replace(name, char(92), '/')")
            con.commit()
        return n
    finally:
        con.close()


def frame_key_of(name: str) -> str | None:
    """- 'L0_C/L0_C_f00007.jpg' -> 'f00007'"""
    m = re.search(r"_(f\d{5})\.jpg$", name)
    return m.group(1) if m else None


def nf_int(n) -> str:
    return f"{int(n):,}"


def features_key(project: Path, work: Path, colmap_line, video, size, gpu, max_features) -> str:
    """- what the features depend on: the images and masks (file size and time), COLMAP, size, device"""
    import hashlib
    h = hashlib.sha1()
    h.update(repr((colmap_line, video, size, gpu, max_features)).encode())
    lst = work / "image_list.txt"
    names = lst.read_text().split() if lst.exists() else sorted(
        str(p.relative_to(project / "images")) for p in (project / "images").rglob("*.jpg"))
    for n in names:
        for p in (project / "images" / n, work / "masks" / f"{n}.png"):
            try:
                st = p.stat()
                h.update(f"{n}|{p.name}|{st.st_size}|{st.st_mtime_ns}".encode())
            except OSError:
                h.update(f"{n}|missing".encode())
    return h.hexdigest()


def reuse_features(work: Path, db: Path, key: str) -> dict | None:
    """- copy the kept features into a fresh database when the key matches; their record, else None"""
    try:
        rec = json.loads((work / "features.json").read_text())
    except (OSError, ValueError):
        return None
    src = work / "features.db"
    if rec.get("key") != key or not src.exists():
        return None
    _remove_db(db)
    shutil.copyfile(src, db)
    return rec


def keep_features(work: Path, db: Path, key: str, gpu: str, images: int):
    """- a copy of the database right after feature extraction, for the next run"""
    try:
        shutil.copyfile(db, work / "features.db")
        (work / "features.json").write_text(json.dumps({"key": key, "device_flag": gpu, "images": images}))
    except OSError:
        (work / "features.json").unlink(missing_ok=True)


def count_matched_pairs(db: Path) -> int:
    """- image pairs COLMAP has compared so far (0 if unknown)"""
    try:
        con = sqlite3.connect(str(db))
        try:
            return int(con.execute("SELECT COUNT(*) FROM matches").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def mean_keypoints(db: Path) -> float | None:
    """- average keypoints per image; matching time grows with its square"""
    try:
        con = sqlite3.connect(str(db))
        try:
            v = con.execute("SELECT AVG(rows) FROM keypoints").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return round(float(v)) if v else None


def count_keypoint_images(db: Path) -> int:
    """- images with at least one keypoint (0 if the database is missing)"""
    if not db.exists():
        return 0
    con = sqlite3.connect(str(db))
    try:
        return con.execute("SELECT COUNT(*) FROM keypoints WHERE rows > 0").fetchone()[0]
    except sqlite3.OperationalError:  # no keypoints table: nothing was extracted
        return 0
    finally:
        con.close()


def check_rig_images(db: Path, config, n_frames: int):
    """- problems that would make rig_configurator fail, in plain words (empty = fine)"""
    con = sqlite3.connect(str(db))
    try:
        names = [r[0] for r in con.execute("SELECT name FROM images")]
    finally:
        con.close()
    out = []
    groups = {}
    for cam in config[0]["cameras"]:
        pre = cam["image_prefix"]
        hits = [n[len(pre):] for n in names if n.startswith(pre)]
        groups[pre] = set(hits)
        if not hits:
            sample = ", ".join(names[:3]) or "none"
            out.append(f"no images start with '{pre}' (database names look like: {sample})")
        elif len(hits) != n_frames:
            out.append(f"'{pre}' has {len(hits)} images, expected {n_frames}")
    full = [g_ for g_ in groups.values() if g_]
    if full:
        common = set.intersection(*full)
        incomplete = set.union(*full) - common
        if incomplete:
            out.append(f"{len(incomplete)} frame(s) miss some views, e.g. {sorted(incomplete)[:3]}")
    return out


def read_images_bin(path: Path):
    """- COLMAP's images.bin -> {name: (qvec_wxyz, tvec)}"""
    out = {}
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        for _ in range(n):
            f.read(4)  # image id
            q = struct.unpack("<4d", f.read(32))
            t = struct.unpack("<3d", f.read(24))
            f.read(4)  # camera id
            name = b""
            while (ch := f.read(1)) != b"\x00":
                name += ch
            npts = struct.unpack("<Q", f.read(8))[0]
            f.seek(npts * 24, 1)
            out[name.decode()] = (q, t)
    return out


def count_points(path: Path) -> int:
    """- number of points in points3D.bin (0 if missing)"""
    try:
        with open(path, "rb") as f:
            return struct.unpack("<Q", f.read(8))[0]
    except OSError:
        return 0


def _remove_db(db: Path):
    """- database plus SQLite side files; leftovers make COLMAP refuse a new database"""
    for f in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        f.unlink(missing_ok=True)


def run_colmap(project: Path, opts: dict, progress, log, cancel: threading.Event):
    """- run all COLMAP steps on the project; returns the model summary for the UI"""
    colmap, env = tool_env("colmap", tool_path("colmap"))
    _line, _cuda, use_gpu, gpu_note = colmap_gpu()
    if opts.get("colmap_device") == "cpu":
        use_gpu = False
        gpu_note = "COLMAP runs on the CPU (chosen in the settings)."
    gpu = "1" if use_gpu else "0"
    log(gpu_note)
    # Pascal/Volta cards: features and matching with COLMAP 4.0.4 on the GPU, the rest with the tested COLMAP
    helper = old_gpu_colmap() if use_gpu else None

    def exe(gpu):
        return helper if helper and gpu == "1" else colmap

    def _run(cmd, *a, **k):
        return run_cmd(cmd, *a, env=None if helper and cmd[0] == helper else env, **k)
    state = {"gpu": gpu}
    t_all = time.perf_counter()
    rec = timing.current()
    timed = []

    def took(name, t0, **units):
        """- record a step's seconds for the timing summary and the estimates"""
        sec = time.perf_counter() - t0
        timed.append(sec)
        if rec is not None:
            rec.add(name, sec, **units)

    def device():
        return "gpu" if state["gpu"] == "1" else "cpu"

    def gpu_step(build, on_line=None, check=None):
        """- run a step on the GPU; if that fails, again on the CPU (unsupported or small GPUs)
        - check: raises RuntimeError when the step exited 0 but produced nothing"""
        def attempt(gpu):
            _run(build(gpu), log, cancel, on_line)
            if check:
                check()
        try:
            attempt(state["gpu"])
        except RuntimeError as e:
            if state["gpu"] != "1":
                raise
            log(f"GPU step failed, continuing on the CPU: {str(e).splitlines()[0]}")
            state["gpu"] = "0"
            attempt("0")
    work = project / "colmap"
    work.mkdir(exist_ok=True)
    from .posecheck import PoseCheck, restore_removed
    restore_removed(project, log)  # frames an earlier pose check removed get their chance again
    (work / "posecheck.json").unlink(missing_ok=True)
    if not (work / "views.json").exists():
        raise RuntimeError("This project has no frames yet. Run the Frames stage first.")
    meta = json.loads((work / "views.json").read_text())
    if meta["count"] < MIN_FRAMES:
        raise RuntimeError(f"This project has only {meta['count']} frame(s). COLMAP needs at least {MIN_FRAMES}, "
                           "better 10 or more: extract again with a longer range or more frames per second.")
    views = meta["views"]
    # plain video: one camera with unknown lens, no rig; COLMAP estimates and refines the intrinsics
    video = meta.get("kind") == "video"
    db = work / "database.db"
    _remove_db(db)
    total_images = meta["count"] * len(views)
    size = views[0]["size"]
    f = views[0]["focal"]

    steps = [("features", 0.0, 0.35), ("rig", 0.35, 0.36), ("matching", 0.36, 0.6), ("mapping", 0.6, 0.98)]
    span = {k: (a, b) for k, a, b in steps}

    def stage(name, frac, msg):
        a, b = span[name]
        progress(a + (b - a) * max(0.0, min(1.0, frac)), msg)

    # 1) features
    def feat_line(line):
        m = PROGRESS_RE.search(line)
        if m and "Processed" in line:
            i, n = int(m.group(1)), int(m.group(2))
            stage("features", i / max(1, n), f"Features: image {i} of {n}")

    stage("features", 0, "Finding features…")
    def feat_cmd(gpu):
        _remove_db(db)  # a failed GPU attempt leaves a half-filled database behind
        cmd = [exe(gpu), "feature_extractor",
               "--database_path", db, "--image_path", project / "images",
               *(["--ImageReader.camera_model", "SIMPLE_RADIAL", "--ImageReader.single_camera", "1"] if video else
                 ["--ImageReader.camera_model", "PINHOLE", "--ImageReader.single_camera_per_folder", "1",
                  "--ImageReader.camera_params", f"{f},{f},{size / 2},{size / 2}"]),
               "--ImageReader.mask_path", work / "masks",
               "--FeatureExtraction.use_gpu", gpu,
               "--FeatureExtraction.max_image_size", str(size),
               "--SiftExtraction.max_num_features", str(int(opts.get("max_features") or (8192 if gpu == "1" else 4096)))]
        if (work / "image_list.txt").exists():
            cmd += ["--image_list_path", work / "image_list.txt"]
        if gpu == "0":
            # COLMAP doubles every image before SIFT by default (first_octave -1). On the CPU
            # that is ~5x slower for the same result (measured in the OSV -> Brush tool).
            cmd += ["--SiftExtraction.first_octave", "0"]
        return cmd

    def feat_check():
        # feature_extractor exits 0 even when every image failed, e.g. a CUDA build without kernels
        # for this GPU ("no kernel image is available", Pascal cards like the Quadro P1000)
        if count_keypoint_images(db) == 0:
            raise RuntimeError("feature_extractor found no features in any image (see the log for COLMAP's errors)")

    t0 = time.perf_counter()
    timing.begin_step("features")
    # the same images as last time (and the same COLMAP, size and device): take the features found then
    feat_key = features_key(project, work, _line + (" + " + helper if helper else ""), video, size, state["gpu"], opts.get("max_features"))
    reused = reuse_features(work, db, feat_key)
    if reused:
        state["gpu"] = reused.get("device_flag", state["gpu"])
        log("Features: the images are unchanged since the last run, so its features are reused "
            f"({nf_int(reused.get('images', 0))} images).")
        stage("features", 1.0, "Features reused")
    else:
        gpu_step(feat_cmd, feat_line, feat_check)
        keep_features(work, db, feat_key, state["gpu"], total_images)
    kp = mean_keypoints(db)
    took("features", t0, images=total_images, out_mp=round(size * size / 1e6, 3), size=size, device=device(),
         reused=bool(reused),
         keypoints=kp)

    # 2) rig
    # COLMAP on Windows may store image names with backslashes; rig prefixes, pair lists and the
    # trainers all expect forward slashes, which Windows accepts as well. Normalise them.
    fixed = normalise_names(db)
    if fixed:
        log(f"Normalised {fixed} image names to forward slashes.")
    sep = "/"
    # projects made before view-prefixed names used images/<view>/fNNNNN.jpg
    v0 = views[0]["name"]
    unique = any((project / "images" / v0).glob(f"{v0}_f*.jpg"))
    rig_warning = None
    if not video:
        config = rig_config(views, sep, unique)
        (work / "rig.json").write_text(json.dumps(config, indent=1))
        problems = check_rig_images(db, config, meta["count"])
        for msg in problems:
            log("Rig check: " + msg)
        stage("rig", 0, "Configuring rig…")
        try:
            _run([exe(state["gpu"]), "rig_configurator", "--database_path", db, "--rig_config_path", work / "rig.json"],
                 log, cancel)
        except RuntimeError as e:
            # without the rig COLMAP still works, only less robustly: keep going and say so clearly
            rig_warning = ("The camera rig could not be set up, so the views were solved one by one "
                           "(less robust). Please send the log to get this fixed.")
            log(f"Rig setup failed, continuing without the rig. {e}")

    # 3) matching
    def match_line(line):
        m = PROGRESS_RE.search(line)
        if m and ("Matching" in line or "Processing" in line):
            i, n = int(m.group(1)), int(m.group(2))
            stage("matching", i / max(1, n), f"Matching: block {i} of {n}")

    stage("matching", 0, "Matching images…")
    matcher = opts.get("matcher", "sequential")
    n_sources = len({f.get("source", 0) for f in meta.get("frames", [])})
    if n_sources > 1 and matcher == "sequential":
        # video pairs stay inside one recording; only the image search ties the recordings together
        matcher = "loop"
        log(f"The project holds {n_sources} recordings: adding the loop search, so they are matched with each other.")
    loop = matcher == "loop"   # Video pairs, then COLMAP's image search for places seen again
    vocab_tree = None
    if loop:
        from .vocab import ensure as ensure_vocab
        vocab_tree = ensure_vocab(log)   # before matching, so a failed download costs no time
    if video and matcher != "exhaustive":
        matcher = "video"  # COLMAP's own sequential matcher: each frame with its next neighbours
    elif matcher != "exhaustive":
        pairs = make_pairs(meta, int(opts.get("overlap", 8)), sep, unique)
        (work / "pairs.txt").write_text("\n".join(f"{a} {b}" for a, b in pairs) + "\n")
        log(f"{len(pairs)} image pairs to match (views that look in similar directions)")

    def match_cmd(gpu):
        if matcher == "exhaustive":
            return [exe(gpu), "exhaustive_matcher", "--database_path", db, "--FeatureMatching.use_gpu", gpu]
        if matcher == "video":
            return [exe(gpu), "sequential_matcher", "--database_path", db, "--FeatureMatching.use_gpu", gpu,
                    "--SequentialMatching.overlap", str(int(opts.get("overlap", 10)))]
        return [exe(gpu), "matches_importer", "--database_path", db, "--FeatureMatching.use_gpu", gpu,
                "--match_list_path", work / "pairs.txt", "--match_type", "pairs"]

    t0 = time.perf_counter()
    timing.begin_step("matching")
    gpu_step(match_cmd, match_line)
    if loop:
        n_look = min(LOOP_NEIGHBOURS, max(1, total_images - 1))

        def loop_line(line):
            m = PROGRESS_RE.search(line)
            if m:
                i, n = int(m.group(1)), int(m.group(2))
                stage("matching", i / max(1, n), f"Loop search: image {i} of {n}")

        log(f"Loop search: each image is compared with the {n_look} that look most alike, wherever they are "
            "in the recording.")
        before = count_matched_pairs(db)
        # the tested COLMAP, on the CPU with the helper: its vocabulary tree is made for that version
        gpu_step(lambda gpu: [colmap, "vocab_tree_matcher", "--database_path", db,
                              "--FeatureMatching.use_gpu", "0" if helper else gpu,
                              "--VocabTreeMatching.vocab_tree_path", vocab_tree,
                              "--VocabTreeMatching.num_images", str(n_look)], loop_line)
        after = count_matched_pairs(db)
        log(f"Loop search added {max(0, after - before)} image pairs ({after} in all).")
    n_pairs = (count_matched_pairs(db) if loop else total_images * (total_images - 1) // 2 if matcher == "exhaustive"
               else total_images * 10 if matcher == "video" else len(pairs))
    took("matching", t0, pairs=n_pairs, matcher=matcher, images=total_images, device=device(), keypoints=kp)

    # 4) mapping
    raw = work / "sparse_raw"
    if raw.exists():
        shutil.rmtree(raw)
    raw.mkdir()
    n_frames = meta["count"]

    diag = []
    DIAG_RE = re.compile(r"(Loaded \d+ edges into pose graph|Found \d+ connected component\(s\)[^\n]*|"
                         r"Marked \d+ image pairs as invalid[^\n]*|discarded \d+ with fewer than \d+ registered frames)")

    def map_line(line):
        m_ = DIAG_RE.search(line)
        if m_ and m_.group(1) not in diag:
            diag.append(m_.group(1))
        m = REG_RE.search(line)
        if m:
            k = int(m.group(1))
            stage("mapping", k / max(1, n_frames if "frames" in line else total_images),
                  f"Mapping: {k} registered")
        elif "Global" in line or "averaging" in line.lower() or "positioning" in line.lower():
            stage("mapping", 0.3, "Mapping: " + line.split("]")[-1].strip()[:80])

    mapper_state = {"mapper": opts.get("mapper", "global")}
    stage("mapping", 0, "Solving camera poses…")

    refine_state = {"refine": "1" if n_frames >= RIG_MIN_FRAMES and not video else "0"}
    if refine_state["refine"] == "0" and not video:
        log(f"Rig kept fixed: {n_frames} frames are too few to refine it safely (needs {RIG_MIN_FRAMES}).")
    lens = "1" if video else "0"  # the Osmo's lenses are calibrated; a plain video's lens is only estimated

    def map_cmd(gpu):
        gpu = "0" if helper else gpu   # the mapping runs with the tested COLMAP, which has no code for this card
        mapper_state["calls"] = mapper_state.get("calls", 0) + 1
        refine = refine_state["refine"]
        for d_ in raw.iterdir():
            shutil.rmtree(d_, ignore_errors=True)
        if mapper_state["mapper"] == "incremental":
            return [colmap, "mapper", "--database_path", db, "--image_path", project / "images",
                    "--output_path", raw,
                    "--Mapper.ba_refine_focal_length", lens, "--Mapper.ba_refine_principal_point", "0",
                    "--Mapper.ba_refine_extra_params", lens, "--Mapper.ba_refine_sensor_from_rig", refine]
        return [colmap, "global_mapper", "--database_path", db, "--image_path", project / "images",
                "--output_path", raw,
                "--GlobalMapper.ba_refine_focal_length", lens, "--GlobalMapper.ba_refine_principal_point", "0",
                "--GlobalMapper.ba_refine_extra_params", lens, "--GlobalMapper.refine_sensor_from_rig", refine,
                "--GlobalMapper.gp_use_gpu", gpu, "--GlobalMapper.ba_ceres_use_gpu", gpu]

    def map_and_pick():
        diag.clear()
        try:
            gpu_step(map_cmd, map_line)
            failed = not any((d / "images.bin").exists() for d in raw.iterdir())
            err = None
        except RuntimeError as e:
            if not ("fewer than 3 registered frames" in str(e) or "Failed to create sparse model" in str(e)):
                raise
            failed, err = True, e
        if failed and mapper_state["mapper"] == "global":
            # the global mapper drops everything when rotation averaging finds no consistent graph;
            # the incremental mapper grows a model frame by frame and copes with harder footage
            log("Global mapper found no consistent model" + (f" ({'; '.join(diag)})" if diag else "")
                + ". Trying the incremental mapper (slower, more robust).")
            mapper_state["mapper"] = "incremental"
            stage("mapping", 0, "Solving camera poses with the incremental mapper…")
            return map_and_pick()
        if failed:
            raise RuntimeError(
                "COLMAP could not connect enough frames to build a model, with either mapper. "
                + (f"COLMAP reported: {'; '.join(diag)}. " if diag else "")
                + "Usually the camera barely moved, the images are blurred, or the views see too little "
                "texture (plain walls). Try more frames per second, the Dense layout, or both lenses. "
                "Details are in the log.") from err
        models = [d for d in raw.iterdir() if (d / "images.bin").exists()]
        sizes = {d: len(read_images_bin(d / "images.bin")) for d in models}
        best = max(sizes, key=sizes.get)
        return best, sizes[best], len(models)

    t0 = time.perf_counter()
    timing.begin_step("mapping")
    best, reg, n_models = map_and_pick()
    check = analyze_model(best, views)
    if not rig_warning and refine_state["refine"] == "1" and (check["lens_offset_steps"] > RIG_MAX_OFFSET
                                          or check["rig_rot_deg"] > RIG_MAX_ROT_DEG):
        log(f"Refined rig is implausible (lens offset {check['lens_offset_steps']:.1f}x the frame step, "
            f"views turned up to {check['rig_rot_deg']:.1f}°). Solving again with the rig fixed.")
        refine_state["refine"] = "0"
        stage("mapping", 0, "Solving camera poses again with a fixed rig…")
        best, reg, n_models = map_and_pick()
        check = analyze_model(best, views)
    took("mapping", t0, images=total_images, mapper=mapper_state["mapper"], attempts=mapper_state.get("calls", 1),
         device="cpu" if helper else device())
    if video:
        log("Camera: one lens, focal length and distortion estimated by COLMAP.")
    elif rig_warning:
        log("Rig: not used (setup failed), every view was solved on its own.")
    else:
        log(f"Rig: {len(views)} views per frame, {'refined' if refine_state['refine'] == '1' else 'fixed'}; "
            f"views within {check['rig_rot_deg']:.2f}° of the calibration.")
    warning = None
    if check["motion"] is not None and check["motion"] < MIN_MOTION:
        warning = (f"The camera moved only {check['motion'] * 100:.0f} % of the distance to the surroundings. "
                   "Positions and depth are unreliable with so little movement: record while walking through "
                   "the space and use a longer time range.")
        log("Warning: " + warning)
    if n_sources > 1:
        # several recordings: say plainly when one of them did not join the model
        src_of = {f"f{f['index']:05d}": int(f.get("source", 0)) for f in meta.get("frames", [])}
        placed = {src_of.get(frame_key_of(n)) for n in read_images_bin(best / "images.bin")}
        missing = sorted(i + 1 for i in set(src_of.values()) if i not in placed)
        if missing:
            w = (f"Recording{'s' if len(missing) > 1 else ''} {', '.join(map(str, missing))} could not be tied to the "
                 "others: COLMAP found no place they both saw, so the model holds only the rest. Add stretches "
                 "that show the same spots, or use Every pair.")
            warning = (warning + " " if warning else "") + w
            log("Warning: " + w)

    t0 = time.perf_counter()
    timing.begin_step("posecheck")
    pose = PoseCheck(project, db, log, cancel)
    if opts.get("pose_check", True):
        stage("mapping", 0.99, "Checking the camera path…")
        best = pose.run(best)
    else:
        log("Pose check off: the model is kept as COLMAP made it.")
    best = pose.level(best)   # down is down, when the camera recorded gravity
    if opts.get("pose_check", True):
        took("posecheck", t0, images=total_images)
    if pose.warning:
        warning = (warning + " " if warning else "") + pose.warning

    out = project / "sparse" / "0"
    if out.exists():
        shutil.rmtree(out)
    shutil.rmtree(project / "colmap" / "sparse_before_floor", ignore_errors=True)   # a floor set on the old model
    out.parent.mkdir(exist_ok=True)
    shutil.copytree(best, out)
    pose.move_removed()
    shutil.rmtree(pose.work, ignore_errors=True)
    reg = len(read_images_bin(out / "images.bin"))
    pts = count_points(out / "points3D.bin")
    log(f"Model: {reg} of {total_images} images registered, {pts} 3D points"
        + (f" ({n_models} partial models, kept the largest)" if n_models > 1 else "")
        + (f"; pose check: {pose.summary()}" if pose.summary() else ""))
    try:
        _run([colmap, "model_converter", "--input_path", out, "--output_path", project / "points3D.ply",
                 "--output_type", "PLY"], log, cancel)
    except RuntimeError as e:
        log(f"Skipped PLY export: {e}")
    progress(1.0, "COLMAP done")
    if rec is not None:
        rec.add("other", time.perf_counter() - t_all - sum(timed))
        timing.facts(colmap=f"{(_line or 'COLMAP').split('(')[0].replace('COLMAP', '').strip() or '?'} ({'CUDA build' if _cuda else 'no CUDA'}), "
                            + (f"features and matching with {OLD_GPU_COLMAP} on the GPU, mapping on the CPU"
                               if helper and device() == "gpu" else f"ran on the {device().upper()}"))
    if rig_warning:
        warning = rig_warning + (" " + warning if warning else "")
    return {"registered": reg, "total": total_images, "points": pts, "models": n_models,
            "rig": "none" if rig_warning or video else ("refined" if refine_state["refine"] == "1" else "fixed"),
            "motion": check["motion"], "warning": warning,
            "replaced": len(pose.replaced), "removed": len(pose.removed), "report": pose.report}
