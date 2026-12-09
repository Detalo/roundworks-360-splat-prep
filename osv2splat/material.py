"""Recording check: how well a recording suits a splat, and what to film differently next time.

- one entry per point: status good / tip / problem, what was found, and advice for the next recording
- reads only what the file records (camera settings per frame, the camera's motion); decodes no video
- the ISO and movement thresholds are judgement, not measured; the blur limit is the one the frame
  choice uses (KF_TURN_BLUR), the exposure and white balance figures come from the COLMAP checks
"""
from __future__ import annotations

import numpy as np

VIEW_FOCAL = 800.0   # px: a standard 1600 px view at 90°


def _clock(s):
    m, s = divmod(int(round(s)), 60)
    return f"{m}:{s:02d}"


def still_ends(t, moving):
    """- whole seconds at the start and at the end with the camera standing still
    - t: sample times; moving: per sample; a second counts as moving when half its samples do"""
    t, moving = np.asarray(t, float), np.asarray(moving, bool)
    if not len(t) or not moving.any():
        return 0.0, 0.0
    secs = np.floor(t - t[0]).astype(int)
    share = np.bincount(secs, moving) / np.maximum(np.bincount(secs), 1)
    busy = np.flatnonzero(share >= 0.5)
    if not len(busy):
        return 0.0, 0.0
    first, last = busy[0], busy[-1]
    span = t[-1] - t[0]
    return float(first), float(max(0.0, np.floor(span - (last + 1))))


def assess(info):
    """- {"checks": [...], "range": suggested (start, end) or None, "summary": counts per status}"""
    from .osv import _lens0_series, read_details, read_shutter
    checks = []

    def add(key, title, status, found, advice=None):
        checks.append({"key": key, "title": title, "status": status, "found": found,
                       "advice": advice if status != "good" else None})

    video = info.kind == "video"
    L = info.lenses[0]
    if video:
        export = abs(info.width / info.height - 2) < 0.02
        add("source", "Source", "problem" if export else "tip",
            "a 360° export (2:1 picture)" if export else "a plain video",
            "Open the original .OSV instead: it keeps the two lenses apart, with their factory calibration "
            "and the camera's motion data." if export else
            "An Osmo 360 .OSV works best: both lenses with their factory calibration and the camera's motion "
            "data. From a plain video, COLMAP has to estimate the lens itself.")
        px = max(info.width, info.height)
        add("resolution", "Resolution", "good" if px >= 3840 else "tip" if px >= 1920 else "problem",
            f"{info.width}×{info.height}", "Film at 4K or more: the splat cannot hold more detail than the video.")
    else:
        add("calibration", "Lens calibration", "good" if info.calibrated else "problem",
            "read from the file" if info.calibrated else "not found, a generic lens model is used",
            "Use the original .OSV from the camera: DJI writes each lens's calibration into it, and the "
            "camera positions come out more accurate with it.")
        add("resolution", "Resolution", "good" if L.width >= 3840 else "tip",
            f"2 × {L.width}×{L.height}" + (" (8K)" if L.width >= 3840 else ""),
            "Film in 8K: every view gets more detail, and so does the splat.")
    d = info.duration
    add("length", "Length", "tip" if d < 15 or d > 300 else "good", _clock(d),
        "Walk a little longer, around what matters: a short recording gives few frames." if d < 15 else
        "Long recordings take long in COLMAP. Pick the stretch you need with Start and End, or film the place "
        "in parts and add them to one project.")
    if video:
        return _result(checks, None)

    if info.colour_profile in ("normal", "dlog"):
        add("colour", "Colour profile", "good" if info.colour_profile == "normal" else "tip",
            "normal colours" if info.colour_profile == "normal" else "D-Log M",
            "Film with the normal colour profile: colours come out of the camera finished, with less noise in "
            "dark areas. D-Log M has to be converted, and the corrections can only approximate its curve.")
    cam = read_details(info).get("camera")
    if cam:
        auto = [k for k in ("iso", "shutter") if cam.get(k) and not cam[k]["fixed"]]
        rng = cam.get("exposure_range_stops") or 0.0
        if cam.get("iso") or cam.get("shutter"):
            # on COLMAP points 0.6+ stops apart: 11.2 levels apart uncorrected, 7.1 corrected, 4.3 locked
            add("exposure", "Exposure", "tip" if auto and rng >= 0.1 else "good",
                f"automatic, {rng:.1f} stops between the darkest and brightest frame" if auto and rng >= 0.1
                else "automatic, but it stayed the same" if auto
                else "locked" + (f" (ISO {cam['iso']['value']}, {cam['shutter']['value']})"
                                 if cam.get("iso") and cam.get("shutter") else ""),
                "Lock ISO and shutter in the camera's PRO mode. Roundworks evens the changes out, but that "
                "takes away only about 60 % of the difference they make between frames.")
        wb = cam.get("wb")
        if wb:
            # evening out took away about a fifth of the extra colour difference (1.5.0 check)
            add("white_balance", "White balance", "good" if wb["fixed"] else "tip",
                f"fixed, {wb['value']}" if wb["fixed"] else f"automatic, {wb['min']} – {wb['max']}",
                "Set a fixed white balance in the camera (about 5500 K in daylight). Evening it out takes away "
                "only about a fifth of the colour shift between frames.")
    iso = _lens0_series(info, "iso")
    if iso is not None:
        med = float(np.nanmedian(iso[iso > 0]))
        add("noise", "Noise", "good" if med <= 800 else "tip" if med <= 3200 else "problem",
            f"ISO {med:.0f} most of the time",
            "Film in more light: at a high ISO the picture gets noisy, which costs COLMAP points and shows in "
            "the splat.")

    suggest = None
    from .extract import KF_TURN_BLUR, movement
    att = movement(info)
    if att is not None and len(att.t) > 2:
        from .motion import _walking, turn_blur
        # turning speed over half a second, to say how fast the fastest turns were
        step = max(1, int(round(0.5 / float(np.median(np.diff(att.t))))))
        ang = [np.degrees(np.arccos(np.clip((np.trace(att.R[i + step] @ att.R[i].T) - 1) / 2, -1, 1)))
               for i in range(0, len(att.t) - step, step)]
        rate = np.array(ang) / (att.t[step] - att.t[0]) if ang else np.zeros(1)
        shutter = read_shutter(info)
        if shutter is not None:
            times = np.arange(0.5, info.duration - 0.5, 1.0)   # about where the keyframes are
            idx = np.clip(np.round(times * info.fps).astype(int), 0, len(shutter) - 1)
            blur = turn_blur(att, times, shutter[idx], VIEW_FOCAL, info.fps)
            blur = blur[np.isfinite(blur)]
            if len(blur):
                share = float(np.mean(blur > KF_TURN_BLUR))
                sh = shutter[shutter > 0]
                add("blur", "Blur from turning", "good" if share <= 0.1 else "tip" if share <= 0.3 else "problem",
                    f"{share:.0%} of keyframes blurred by over {KF_TURN_BLUR:g} px; shutter "
                    + (f"1/{1 / sh.min():.0f}" if np.ptp(sh) < 1e-6 else f"1/{1 / sh.max():.0f} – 1/{1 / sh.min():.0f}")
                    + f" s; fastest turns about {np.percentile(rate, 95):.0f}°/s",
                    "Turn more slowly, and use a shorter shutter (1/500 s or faster, in the camera's PRO mode; it "
                    "needs good light): the blur grows with both. Roundworks swaps a blurred keyframe for a calmer "
                    "frame nearby where there is one.")
        if att.accel is not None:
            # the accelerometer shows walking, not a camera moved slowly by hand: never more than a tip
            walking = _walking(att)
            share = float(np.mean(walking))
            head, tail = still_ends(att.t, walking)
            found = f"walking {share:.0%} of the time"
            if share >= 0.3 and (head >= 3 or tail >= 3):
                found += ", standing still " + " and ".join(
                    x for x in (f"for the first {head:.0f} s" if head >= 3 else "",
                                f"for the last {tail:.0f} s" if tail >= 3 else "") if x)
                suggest = (head if head >= 3 else 0.0, info.duration - tail if tail >= 3 else info.duration)
            add("movement", "Movement", "good" if share >= 0.3 else "tip", found,
                "Walk slowly through the place and around what matters, rather than standing and turning on the "
                "spot: COLMAP places the camera from how the view shifts as it moves. Moving the camera by hand "
                "works too, as long as it moves through the place and does not only turn. Auto leaves out the "
                "frames it takes for standing still.")
    return _result(checks, suggest)


def _result(checks, suggest):
    order = {"problem": 0, "tip": 1, "good": 2}
    checks.sort(key=lambda c: order[c["status"]])
    summary = {s: sum(c["status"] == s for c in checks) for s in order}
    return {"checks": checks, "range": list(suggest) if suggest else None, "summary": summary}
