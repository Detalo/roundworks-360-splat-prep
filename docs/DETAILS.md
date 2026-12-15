# Roundworks – details

Background for anyone who wants to know exactly what Roundworks does. For getting started, the [README](../README.md) is enough.

## Pipeline

```
.OSV ──► sharp frames ──► pinhole views + mask ──► COLMAP (rig) ──► Brush / LichtFeld Studio
```

1. **Reads the OSV directly.** An OSV is an MP4 with two HEVC fisheye tracks (one per lens) and DJI metadata tracks. The metadata holds each lens's factory calibration, which the tool uses. You don't need to calibrate or stitch anything.
2. **Mask.** Paint over yourself (and anything else that moves with the camera) on the stitched 360° preview. One mask applies to every frame. COLMAP gets a wider one: see [Two masks](#two-masks).
3. **Frames.** Takes the camera's keyframes (or samples N frames per second) and avoids motion blur: a keyframe clearly more blurred than its neighbours, or one the camera's turning blurs by more than 1.5 px, is swapped for a sharper frame near it; with every frame decoded, the sharpest of every few candidates is kept.
4. **Views.** Reprojects each lens into several undistorted pinhole views (Light: 3, Standard: 5, Dense: 9 per lens). Views that are mostly masked are skipped.
5. **COLMAP.** Extracts features (respecting the mask), registers all views of one frame as a rigid **camera rig**, matches only views that look in similar directions, and solves poses with the global (or incremental) mapper. The largest model is checked for frames off the camera path (see [Pose check](#pose-check)) and written to `sparse/0`.
6. **Training.** Starts Brush or LichtFeld Studio on the project folder.

## Installed programs

| | macOS | Windows |
|---|---|---|
| Python 3.10+ | Homebrew (`python@3.12`) | `winget` (Python 3.12) |
| numpy, OpenCV | `.venv` in the tool folder | same |
| FFmpeg | `brew install ffmpeg` | BtbN build from GitHub |
| COLMAP 4.2.1 | official arm64 zip (Intel Macs: `brew install colmap`) | official zip: CUDA build with an NVIDIA GPU, else no-CUDA |
| Brush 0.3.0 | official release → `~/Applications/Brush` | official release |

Downloads from GitHub releases (COLMAP, Brush, FFmpeg on Windows) are checked against the SHA-256 checksum GitHub publishes for each file; a file that doesn't match is deleted and not installed. DJI's LUT is checked against the checksum of the file DJI published. Homebrew checks its own downloads.

By hand: Homebrew itself (asks for your password), the NVIDIA driver, and LichtFeld Studio (NVIDIA only, not on macOS). `python -m osv2splat.install --dry-run` shows the plan without downloading.

Programs already installed are found on `PATH` and in the usual folders. Anything else can be set under **Programs** in the app.

**Tested versions.** COLMAP and Brush are installed in the version this Roundworks release was built and tested with (COLMAP 4.2.1, Brush 0.3.0), not simply the newest: a new release can rename options or compute differently. The versions move up with a Roundworks release once the newer ones are tested. **Programs** shows the installed version next to the tested one and, checked on GitHub at most once a day, a newer release with a link to it. Roundworks never installs that one by itself; if you install it by hand, it may work or may not. FFmpeg (BtbN build on Windows, Homebrew on macOS) stays on the newest build; its command line does not change.

## GPU

The tool uses the GPU wherever it actually works on the machine, and says so in the app:

| Step | macOS | Windows |
|---|---|---|
| Video decoding | Apple VideoToolbox | NVIDIA NVDEC, else Direct3D 11 (AMD/Intel/NVIDIA), else Intel Quick Sync |
| COLMAP features + matching | CPU (the Homebrew build has no GPU) | CUDA, when the COLMAP **CUDA** build is installed *and* an NVIDIA GPU is present |
| Training | Brush (Metal) | LichtFeld Studio (CUDA) or Brush |

Each hardware decoder is tested on the opened file. The first one that delivers frames is used, and the CPU is the fallback. On Windows with an NVIDIA card, download the COLMAP release named `...-windows-cuda.zip`, not `...-nocuda.zip`.

## Updates

**Updates from the app:** click the version number at the bottom right and choose a newer `roundworks-<version>.zip` from the releases page. The app checks the zip first (one folder `roundworks-<version>/` with `osv2splat/__init__.py`; paths that leave the folder, links and oversized files are refused) and says whether it is newer, the same or older. **Install and restart** then:

1. copies every file the update touches, and the whole `osv2splat/` folder, to `.update/backup-<old version>/` (only the latest backup is kept),
2. replaces the files one by one (written next to the target, then renamed over it), deletes code files the new version no longer has, and installs the Python packages again if `requirements.txt` changed,
3. restarts: the launcher starts a small supervisor that runs the server as a child process; the server exits with code 3, the supervisor starts the new version, and the page reloads once it answers.

If the new version exits with an error within 30 seconds, the supervisor puts the backup back and starts the old version again; the app says so. `.venv`, the settings (`~/.osv2splat`), the installed programs and your projects are never touched. An update is refused while a run is going. Tested on macOS (update, removed files, roll-back after a broken version); the Windows path is written the same way but not tested yet.

**By hand:** download the newer release and unzip it over the old folder. The same things stay.

**Making a release** (maintainers): set the version in `osv2splat/__init__.py`, add its section to `CHANGELOG.md`, commit to `main`, then `python scripts/make_release.py --publish`. It builds `dist/roundworks-<version>.zip` with `git archive`, tags `v<version>` and creates the GitHub release with that file and the changelog section as notes.

## Scrubbing previews

**Scrubbing:** after a recording is opened, a small preview of every keyframe is made in the background (one fast pass, a few seconds). While you drag the time slider, the nearest keyframe is shown at once; when you stop, the exact frame follows in full resolution.

## Ordinary videos

**Ordinary videos:** MP4/MOV files from a phone or action cam open too. The frame is shown with black bars in the preview, the mask works as usual, and each frame becomes one image (long side = the image size). Lens, layout, exposure and lens-matching settings are hidden. COLMAP then works without a rig and estimates the lens itself (`SIMPLE_RADIAL`, one camera, focal length and distortion refined), with its sequential matcher. The estimated focal length can be off by 10–20 % on footage with little texture, and portrait phone clips (rotation metadata) are not tested yet. The [pose check](#pose-check) runs on them too: it checks the camera path, and the orientation as well when the video carries the camera's own orientation data.

## Recording check

**Recording check:** a newly opened recording is checked in two steps (the **Check** button in the bar opens it again; the box at its foot switches it off for every recording that opens). **Close** (or Esc) leaves it at any step, to set everything yourself; only **Done** applies the range it suggests. It reads only what the file records and decodes no video.

- **Material:** each point is marked good, could be better, or a problem, with what to film differently next time. Lens calibration (missing: problem), resolution (below 8K: could be better), length (under 15 s or over 5 minutes), colour profile (D-Log M: could be better), exposure and white balance (automatic and changing: could be better, with how much they changed; evening out takes away about 60 % of the exposure difference between frames and about a fifth of the colour shift), noise (the ISO most of the time: up to 800 good, up to 3200 could be better, above that a problem), blur from turning (the share of keyframes, one per second, blurred by more than 1.5 px in a 1600 px view, from the camera's motion data and the shutter time: up to 10 % good, up to 30 % could be better; with how fast the fastest turns were) and movement (the share of the time spent walking, from the accelerometer: from 30 % good, below that could be better; the accelerometer does not see a camera moved slowly by hand, so it is never marked a problem). Plain videos get source, resolution and length; a 2:1 export is a problem, with a pointer to the `.OSV`. The noise and movement limits are judgement, not measured. **Everything the file records** at the foot of the step shows when and with what the recording was made, and for ISO, shutter and white balance whether they were **fixed** or **automatic** (with range and how often they changed), plus whether both lenses used the same settings.
- **Settings:** what was set up from the file, and can be changed right there: the [quality level](#quality-levels), the colour conversion (picked from the file's colour profile), whether exposure and white balance are evened out (with how much they changed), with the time estimate under them. Then the range, and whether the mask is painted yet: if not, **Mask below the horizon** masks everything under it in one click. When you walked for at least 30 % of the time and stood still for 3 s or more at the start or the end, it offers to leave that out: **Done** then sets Start and End. A recording over 5 minutes gets a hint to use only the part you need.

**How to film for a splat:** a short list for the next recording, from the empty preview and from the recording check. Camera (Osmo 360, PRO mode): 8K and the normal colour profile; shutter 1/500 s or faster (turning at 40° per second smears about 1 px at 1/500 s and about 6 px at 1/100 s in a 1600 px view); ISO locked, as low as the light allows (up to about 800 stays clean); white balance fixed, about 5500 K in daylight. Walking: keep moving slowly, turn slowly, walk around what matters, pass places twice for the loop search. Light and place: bright, even light; little that moves; glass, mirrors and plain walls give COLMAP little to hold on to. Length: one to five minutes per recording, larger places in parts added to one project.

## Quality levels

**Quality** under Source sets the settings that trade time for detail:

| | Quick test | Standard | Best |
|---|---|---|---|
| Frames per second | 0.5 | 1 | 1 |
| Views per lens | 3 (Light) | 5 (Standard) | 9 (Dense) |
| Image size | 1200 px | 1600 px | 2000 px |
| Matching | Video pairs | Video pairs | Video pairs + loop search |
| Training steps | 7,000 | 30,000 | 30,000 |
| Training resolution | 1024 px | Full | Full |

Best stays at one frame per second: above that, Auto decodes every frame instead of only the keyframes, which makes the Frames stage about four times slower; denser views and the loop search add more for the same time. The levels are a starting point, not measured optima. Change one of these settings yourself and no level is marked. **Reset settings** (shown when something differs) puts every setting back to how Roundworks starts, apart from the recording, project folder, range, colours, the exposure switch and the trainer. When **Run** is off, a line under the stages says why.

## Command line

Command line, same pipeline without the mask painter:

```bash
.venv/bin/python -m osv2splat.cli recording.OSV out_folder --fps 1 --preset standard --mask-bottom 45
```

## Project folder

Use a full path to a new folder, an empty one, or one this tool made before (it has `project.json` or `colmap/views.json`). A run replaces `images/` and `masks/`, so other non-empty folders are refused.

```
<project>/
  images/<view>/<view>_f00001.jpg   pinhole views, e.g. images/L0_C/L0_C_f00001.jpg
  images/masks/<view>_f00001.png    masks where Brush looks for them (black = ignore)
  masks/<view>/<view>_f00001.png    the same masks in the usual dataset place
  sparse/0/                         COLMAP model: cameras, images, points3D, rigs, frames (.bin)
  images_removed/                   frames the pose check took out, with removed_frames.txt (only if any)
  points3D.ply                      sparse point cloud for a quick look
  colmap/                           database, rig.json, pairs.txt, image_list.txt, views.json
  colmap/masks/<view>/…jpg.png      COLMAP's masks: wider than the training masks (see Two masks)
  colmap/sparse_before_floor/       the model before Set floor in the 3D view (only then)
  splat/                            trainer output (Brush saves halfway and at the end)
  timings.txt                       how long each step of the last run took, with the computer (see Time estimates)
  colmap/timings.json               the same with every amount, for the estimates
  colmap/run_log.json               the last run's log, for the Debug report (stays on your computer)
  colmap/features.db                features of the last COLMAP run, reused while the images stay the same
  project.json                      source file and options of the last run
```

Brush 0.3 looks for masks in a `masks` folder next to the image's own folder, matched by file name without extension. With images in per-view subfolders, that is `images/masks/`, which is why image names carry the view name. Tested: Brush ignores masked pixels there and does not pick up masks anywhere else. COLMAP gets `image_list.txt` so it doesn't treat those masks as photos.

View names: `L0` is the front lens, `L1` the back lens. `C` centre, `L`/`R` left/right, `U`/`D` up/down, plus the diagonals in Dense.

Every stage can be re-run on its own: untick Frames to re-run only COLMAP with other settings, or untick both to start training only.

## Several recordings in one model

**Project folder → Frames already here: Add this recording** (shown once the folder holds frames) puts several recordings of the same place into one model: two walks, both directions of a path, or the same place another day. Run the first recording as usual. Then open the next one, set its range and mask, choose **Add this recording** and run again with the same project folder; **Replace them** (the default) extracts the frames anew as before. The new frames are numbered on (`f00020`, `f00021`, …), each recording keeps its own mask and brightness correction, and `colmap/views.json` lists the recordings under `sources`. Lenses, view layout and image size must be the same, or the run stops with a message. Command line: `--append`. In the queue, an entry that adds a recording keeps its folder instead of getting `_2`.

COLMAP matches all frames together. Video pairs stay within one recording, so the **loop search** is added by itself: it finds the images that look alike across recordings and ties them together. When a recording cannot be tied to the others (no spot both saw), COLMAP builds separate parts and the result says which recording is missing from the model. The pose check checks each recording's camera path and points on its own; the camera's orientation data, and with it the levelling by gravity, is not used for projects with several recordings yet.

## Using only one lens

**Views → Lenses: Both / Front only / Back only.** With one lens, only that lens's views are written, so you can stand behind the camera and keep yourself out entirely. The preview darkens the half that is left out: the **front** lens is the middle of the preview, the **back** lens the left and right edges. The rig, masks and exposure correction work the same; matching the back lens to the front is skipped. Command line: `--lenses front` or `--lenses back`.

## Camera rig

All views of one moment come from the same camera, so COLMAP treats them as one **rig**: it places a frame once and every view follows from the known lens geometry. A view that sees only a bare wall is still placed correctly when another view of the same frame sees something distinctive. The tool writes `colmap/rig.json` and runs `colmap rig_configurator` before matching; the model contains `rigs.bin` and `frames.bin`.

COLMAP may *refine* the rig (mainly the few-centimetre gap between the lenses, which the tool does not know). That only works with enough data:

- With fewer than 15 frames the rig stays fixed.
- After solving, the tool checks the refined rig. If the lenses drift more than half a frame step apart, or a view turns more than 1.5°, it solves again with the rig fixed.
- If the camera moved less than 30 % of its distance to the surroundings, the result warns: depth and positions need movement, and a rig cannot replace that.

**What the refined rig shows on the Osmo 360.** On every refined run of the test recording, COLMAP turned the back lens as a whole by **0.43–0.46°** against DJI's factory calibration (about 6 px at 1600 px) and moved it slightly; the five views of each lens stayed within 0.03° of each other. More connections between the lenses (the loop search: 338 instead of 81 shared points) did not change it, so it is likely a real difference to the factory values, and the refined rig takes care of it. To see whether it shows in the splat, the same 30 s were trained in Brush with the front lens only and with both lenses, and compared on the same 19 held-back front-lens views: 17.26 against 17.22 dB, no doubled edges, the version with both lenses a little softer (about 20 % less edge contrast). The visible ghosts in that test were people walking through the picture. With fewer than 15 frames the rig stays fixed at the factory values, so that 0.4° stays in.

## Pose check

On by default; untick **COLMAP → Check camera poses and points** (command line: `--no-pose-check`) to keep the model exactly as COLMAP made it. Its aim: no frame with a wrong pose reaches the trainer, because a wrong pose shows up as an offset or a ghost in the splat. One pose per frame is checked, since the rig's views move together.

**What counts as wrong:**

- **Turned away from the camera's own orientation.** Many cameras record how they were turned, from their gyro and accelerometer. Every recording is searched for it, the first source with data is used:

  | Track | Cameras | What is read | Tested |
  |---|---|---|---|
  | `djmd` | DJI Osmo 360, other DJI cameras that store it | attitude quaternion per frame (field 3.2.9) | Osmo 360: matches COLMAP to ~0.3–0.4°. DJI O4 Air Unit: has no orientation there |
  | `gpmd` | GoPro HERO8 and later; older ones via the gyro | `CORI` orientation per frame, otherwise `GYRO` integrated | format only, no real file yet |
  | `camm` | phones and 360 cameras that write Google's Camera Motion Metadata | orientation (type 0), otherwise gyro (type 2) integrated | format only, no real file yet |

  The data is lined up with COLMAP first (one fixed turn between the camera body and the view, one between the two worlds, the latter per frame from its neighbours so slow gyro drift does not count). If it then matches worse than 1.5° on average, it is not used and the log says so: data read the wrong way can only switch this check off, never remove frames. Otherwise a frame more than **2°** away is wrong. The recording must still be where the project was made from.
- **Out and back.** The camera path is followed in recording order, as speed per second of video, so uneven frame spacing does not count. A step at least 3× faster than the steps both before and after it is a **jump**; a frame with a jump in and a jump out is wrong. Standing still or speeding up does not count: a change of pace is matched on one side.
- **Held by too few points.** COLMAP places a frame through the 3D points it sees. For every frame the check counts them and measures how far they miss it in the image. Fewer than **20 %** of a normal frame's points, or a median miss above **3 px** (normal: under 1 px), is wrong. This needs no orientation data, so it works for every video. On a real Osmo 360 run the one frame COLMAP had turned 2.5° wrong was held by 8 % of the usual points; frames turned or moved on purpose missed their points by 144 and 655 px.
- **Far from the expected position.** A curve through the two frames on either side, in time, says where a frame should be. That estimate is rough (median 13 % of a step, up to 150 % where the walk changes), so a frame more than 0.75 of a step off is only placed again, never removed for that alone. Orientation can't be estimated this way at all (5° median error while turning), which is why the camera's attitude is used for it.

The camera's position cannot be taken from the recording: there is no GPS, and position from the accelerometer drifts within seconds.

**What happens:**

- **Wrong or doubtful frames** are taken out of the model (`colmap image_deleter`) and placed again on their own against the fixed rest of the model (`colmap image_registrator`, about a second). In tests, a frame turned by 8° and one moved off the path both came back to within 0.02° of their original pose. Frames that are still wrong, or cannot be placed, are removed.
- **A break**, after which the path goes on normally: the model consists of two parts that do not fit together. Placing one frame again does not help there, so the smaller part is removed, as long as it is at most a third of the frames. Beyond that the result only warns.
- **Points again.** When frames were placed again or removed, `colmap point_triangulator` adds the 3D points for the final poses. The poses stay exactly as they are; removing a frame no longer thins out the point cloud.
- **A bent model.** Over a long walk, small errors can add up so that the model slowly bends: a floor that tilts, the same wall twice. The check above lines each frame up only with its neighbours and does not see that. But the Osmo 360's orientation is levelled by gravity, which does not drift: mapped through every frame into COLMAP's model, "up" stays put unless the model bends. Real Osmo 360 models lean less than 1° over the whole walk. Frames in a stretch that leans more than **2°** away from the rest are removed, up to a third of the frames; beyond that the result warns and suggests the Incremental mapper. In a test, a model bent step by step up to 6° lost exactly the frames past 2°. GoPro and phone data are not levelled the same way, so this needs an Osmo 360 recording.
- **Blurred frames.** Every frame's sharpness is measured inside the mask (variance of the Laplacian, median over its views) and compared with the five frames on either side, since speed and light change slowly. A frame less than **half** as sharp is removed: placing it again would not make it sharp, and it would soften the splat.
- **Points before training.** The trainers start from COLMAP's points. COLMAP drops the worst itself (over 4 px, under 1.5°); the check also removes points that miss their images by more than **2 px** on average, whose rays meet at under **2°** (unsure depth), that are more than 5× the usual gap for their distance from any other point, or that lie within a quarter step of a camera (the person filming, a pole). The model is written out as text, loses those points and comes back, so the poses do not change. On an Osmo 360 walk this removed about 16 % of the points, on a drone video about 7 %.
- Limits: the check needs at least 8 frames. It never removes two neighbouring frames as single outliers and at most 10 % of the frames that way; more than that means the whole model is unreliable, and it only warns.

**Levelling.** COLMAP chooses its own world: the model can come out tilted or upside down. When the recording holds the camera's orientation levelled by gravity (Osmo 360: the camera's world has z pointing down; its accelerometer at rest reads along -z, against gravity), the model is turned at the end so that gravity points along **+y** (COLMAP's convention: an upright camera's y axis points down) and the first frame looks along **+z**, level. `colmap model_transformer` turns points and cameras together; distances and the fit between them do not change. On a 30-frame walk the model had been tilted by 11.6°; afterwards the front view's image "down" pointed along +y within 3° and 96 % of the points around the walk lay below the cameras. Without such data (ordinary videos so far) the model keeps COLMAP's orientation. Levelling also runs when the pose check is switched off. It has its own, looser limit: the orientation data must match COLMAP to **4°** in the median (the pose check judges single frames only below 1.5°), and the frames must agree on where up is to **2°**. An error in the orientation data turns all frames alike and does not move "up", so a walk that starts with the camera tilted, where the data may match only to 1.7°, is still levelled. When it is not, set the floor by hand in the [3D view](#3d-view).

**Report.** The **Pose check** button next to *Run log* opens a top view of the walk: COLMAP's points in grey, the camera path in black, and red marks where the check intervened: a dot with a dashed line from the old position for a frame placed again, a cross for a removed one, green for a frame checked again that fits, an ochre ring for one that does not fit but was kept because removing it would take too many. The list beside it names each frame and why. "Up" comes from gravity when the camera recorded its orientation, otherwise from the flattest direction of the path. The data is in `colmap/posecheck.json`; the button also appears when an existing project folder is picked.

Removed frames are left out of `sparse/0`, their images and masks move to `images_removed/`, and `images_removed/removed_frames.txt` lists each frame with its time and the reason. The log and the result line say how many were placed again or removed. Running COLMAP again puts everything back first. Running the Frames stage again deletes `images_removed/`.

**Features kept for the next run:** after COLMAP has found the features, a copy of its database is kept (`colmap/features.db`). Running COLMAP again with the same images, masks, image size, device and COLMAP version takes them over instead of searching again, so trying another matching option or mapper skips that step (on an M1 about a third of the COLMAP time). Running the Frames stage again throws the copy away.

For projects made before the check existed:

```bash
.venv/bin/python -m osv2splat.posecheck <project>            # check, rewrite sparse/0
.venv/bin/python -m osv2splat.posecheck <project> --dry-run  # only report
```


## Two masks

The trainers and COLMAP get different masks. **The trainers** get the painted mask: those pixels are black in the images and ignored in training. **COLMAP** gets a wider one, `colmap/masks/`: the painted mask grown by **COLMAP → Mask margin** (3° by default), plus whatever is painted on the **COLMAP only** layer. The images are not blacked out there, so the splat keeps that part of the picture.

The point: COLMAP must never take a point on you or the stick, or the poses go off; the splat should lose as little as possible. A generous mask for COLMAP and a tight one for training gives both. The margin catches a mask that misses you by a little. The COLMAP-only layer is for what is part of the scene but moves or has no fixed points: sky and clouds, water, trees in the wind, traffic.

In the mask tools, **Splat + COLMAP | COLMAP only** chooses the layer you paint on (**C** switches). The mask shows dark with a red rim; what only COLMAP ignores, the margin included, shows as a light cross-hatch with a thin dark line where COLMAP's mask ends. Each layer is saved per recording. **Clear mask** clears the layer you paint on; *Mask below* and *Auto mask* always go into the mask. The margin is measured in each pinhole view (exact angle everywhere); the preview draws it in the 360° picture, where it is exact at the horizon and too narrow sideways towards the poles. On ordinary videos the margin is as wide as it looks in the preview.

A view is skipped (*Skip views masked over*) only by the mask, so painting for COLMAP only never removes a view; the view chips show the COLMAP share in their tooltip when it differs. Sharpness and lens matching measure inside COLMAP's mask. Margin 0 with nothing painted for COLMAP only gives one mask for both, as before 1.6. Command line: `--colmap-margin DEG` and `--mask-colmap mask.png` (equirectangular, white = keep). The equirectangular masks are kept as `colmap/mask_equirect.png` and `colmap/mask_colmap_only_equirect.png`.

## Auto mask

**Auto mask** (next to *Mask below*, marked *experimental*: it often misses parts of you, so always check it) suggests a mask for what moves with the camera: you, the selfie stick, a mount. Those stay put while the surroundings pass by. Held on a stick, though, the camera tilts and turns against your body with every step, so with the Osmo 360's own orientation every frame is first turned into a level view facing the smoothed walking direction, where you do stay put; the mask found there is turned back into every frame and joined, so it covers you in all of them. Roundworks takes 32 keyframes spread over the chosen range (or the whole recording when the range is short), and for every pixel measures how well the local pattern of each frame matches the median frame; where it keeps matching, the picture stood still with the camera. Plain areas (sky, dark clothes) say nothing on their own, so below the horizon the mask is filled from the bottom up to the highest steady outline, then widened by about 2°. The suggestion is added to what is painted, so check it by scrubbing and paint or erase where it is off. It needs a walk: when the camera hardly moves, everything stays put and Roundworks says so instead. Your shadow on the ground is not found (its inside changes with the ground).

## Matching

**COLMAP → Matching** decides which pairs of pictures COLMAP compares to find shared points:

- **Video pairs** (default): views of the same and the next frame that look in similar directions, plus the same view a few frames apart and at doubling distances (2, 4, 8, … frames). Fast, and enough for most walks. It never compares the front lens with the back lens a few frames apart, or a place you walk past twice, so those views are only loosely tied together.
- **Video pairs + loop search:** the video pairs first, then COLMAP's image search (`vocab_tree_matcher`): every image is turned into "visual words" with COLMAP's vocabulary tree and compared with the **50** images that look most alike, wherever they are in the recording. That ties a place you walked past more than once, and what the back lens saw after the front lens, so those views no longer sit slightly apart (a common source of doubled objects). Look-alike structures (identical windows, rows of trees) can be matched wrongly; COLMAP's geometric check removes most of them. The vocabulary tree is COLMAP's own file (72 MB, Flickr 100K, 256K words), downloaded once from COLMAP's GitHub release and checked against the checksum COLMAP names for it; it is kept with the other tools.
- **Every pair:** every image with every other. It finds every connection there is, but the time grows with the square of the image count *and* with the square of the keypoints per image: 918 images of a furnished room took about 70 minutes of matching on an RTX 3060, against seconds with Video pairs. The menu shows for the current settings how much longer it takes (e.g. *~36× as long*), and the note below it counts the pairs. If a splat shows ghosts or doubled objects, try the loop search first, then Every pair.

Command line: `--matcher sequential|loop|exhaustive`.

## Time estimates and timings

**Before a run**, the note under *Run these stages* estimates Frames and COLMAP for the current settings, e.g. *Frames under a minute, COLMAP 22–46 min*. It counts what the run will do (video frames to decode, images, image pairs) and multiplies by speeds measured on an M1 MacBook Air (CPU) and a Ryzen 7 5800X with an RTX 3060 (COLMAP's CUDA build), last tuned with the timing reports of 1.3.0. With *Every frame* or *By movement*, ffmpeg decodes every frame of the range to hand over a few, so the length of the range sets the decoding time, not the frames kept. Matching assumes a textured scene of about 6,000 keypoints per image, so dark or plain scenes finish sooner than shown and richly textured ones later (a run with 10,000 keypoints per image matched about 1.7× as long as estimated). Mapping is shown as the widest range: its time depends on the scene, and it sometimes has to run twice (another mapper or a fixed rig).

**Learning:** after every finished run, each step's real time is compared with the built-in speed, per computer and per CPU/GPU. The estimate then uses the median of the last five runs. Until a computer has finished a run, the note says the estimate is rough. The runs are kept in `~/.osv2splat/timings.jsonl`; delete it to start over.

**While a run goes**, the run box says when it will be done, e.g. *Running · 1 min · finishes in ~2 min (21:41)*. It starts from the estimate and adapts: a step that ran slower or faster than planned moves the rest of that stage along, matching is worked out again with the keypoints the images really have, and the running step counts its own progress more the further it is. The number counts down smoothly instead of jumping when COLMAP reports in blocks.

**After a run**, **Timings** shows how long each step took, with the amounts it worked on and the computer (operating system, CPU, RAM, GPU, driver). The same text is saved as `timings.txt` in the project folder. It contains no file paths or user names. To help the built-in speeds for other computers: **Copy**, then on GitHub **Issues → New issue → Timing report**. Issues are public.

**Debug report:** when a run fails or behaves oddly, **Run log → Debug report** saves a text file with everything needed to look into it: the Roundworks and program versions, the computer (OS, CPU, RAM, GPU, compute capability, driver), the run's settings, what the Frames stage made (frame times, sharpness, turn frames), the timings, the result and the full log including the tool output. It is anonymised: the project and recording paths, the recording's file name, the home folder, the user and computer names and e-mail addresses are replaced by placeholders such as `<project>` or `<user>`, and any other path by `<path>`. The run's log is kept as `colmap/run_log.json` in the project, so the report also works after the app was restarted. Look through the file before you send it.

**Disk space:** the same note says how much the project will take (about 2.4 MB per image at 1600 px: the image, COLMAP's database and model; plus about 1.6 GB when Training is included) and warns in red when the drive holds less.

## Quality

**Training → Measure quality** has Brush hold back every 8th image and, at the end, render the splat from those cameras (`splat/eval_<steps>/`). **Quality** (at the bottom) then shows each held-back photo next to its render, the farthest off first, with PSNR in dB inside the mask: higher is closer; 20 dB and more looks close, under 15 dB clearly off. The number depends a lot on the scene, so compare runs of one recording (Video pairs against the loop search, more frames per second, a different mask), not different recordings. The splat learns from 1 in 8 images fewer, so leave it off for the final splat. Brush only; the command template takes `{eval}` (added at the end when a template has none).

## Queue

**Add to queue** (next to Run) keeps the open recording, the range, the mask and all settings, and runs **Frames and COLMAP** for it after the runs before it, one at a time. Training is not part of it: Roundworks only starts the trainer and does not wait for it, so several trainers would run at the same time. Start training afterwards per project.

- Every entry gets its own project folder. When the folder is already used by another entry or holds a project, `_2`, `_3`, … is appended; the message after adding says which.
- The queue runs on the server, also with the browser tab closed. The page follows whichever run is going, with progress and time left.
- **Queue** (at the bottom, once something is queued) lists every entry with its status and estimated time, and has **Pause**/**Resume**, **Open folder**, **Remove** and **Clear finished**.
- Cancelling a queued run pauses the queue instead of going on with the next one.
- The queue is kept in `~/.osv2splat/queue.json` and survives a restart of the app; a run that was going at that moment is marked *Interrupted*.

## 3D view

**3D** (at the bottom, once the project has a COLMAP model) shows the point cloud in its photo colours (or grey, to see the shapes) and the camera path in red, with a short line per camera for where it looked and a tick for up. The model is levelled when the camera recorded gravity.

Drag to turn, Shift-drag or right-drag to move, scroll to zoom, double-click or **Reset view** to start over; arrow keys and +/− work when the view has focus. Click a camera to see its frame and time; **Show in preview** jumps there in the video. Large models are thinned to 80,000 points for the view.

**Set floor** turns a model that came out tilted: click three points on the floor, far apart (turn the view first so you see the floor; Esc cancels). Roundworks fits the floor through the model's points around the clicks, so one click on a chair or a wall does no harm, and turns points and cameras together with `colmap model_transformer` so that the floor is level, down points along +y and the first frame looks along +z. Three points on a line are refused, and so is a plane with more than a fifth of the points below it (a table top, for example). Three clicks all on one wall are not caught: the message says how far the model turned, and if it now lies on its side, **Undo floor** and pick again. The model as COLMAP left it is kept in `colmap/sparse_before_floor`: **Undo floor** puts it back. A new COLMAP run starts fresh and drops it. The splat follows only when it is trained again.

## Performance notes

- Without a GPU, COLMAP uses at most 4096 features per image and skips the default 2x upscaling (`first_octave 0`). About 5x faster for the same registration. With a GPU it uses 8192.
- If a COLMAP step fails on the GPU (e.g. a card the CUDA build doesn't support), it is repeated on the CPU automatically. **Compute on → CPU only** forces the CPU from the start.
- **Training resolution 1024 px** makes Brush about 4x faster on an M1, at the cost of fine detail.
- **Every pair** matching grows with the square of the image count; see [Matching](#matching).

## Frame source and speed

**Frames → Frame source:**

- **Keyframes only:** the Osmo 360 stores one complete picture (keyframe) per second; every other frame is built from its predecessors. Decoding only the keyframes skips the rest of the video: about **4x faster export overall** (30 s of video: 11 s instead of 44 s on an M1). At most one frame per second. **Blurred keyframes are replaced:** a keyframe less than 70 % as sharp as the keyframes around it (median of five on either side) gets a second look: the video is decoded for ±0.25 s around it (up to 30 frames per second) and the sharpest frame there replaces it when it is at least 15 % sharper. Frames between keyframes are compressed harder, which is why a clear gain is required. The log says how many were checked and replaced; `colmap/views.json` keeps the original keyframe time as `keyframe`. **Blur from turning** (Osmo 360): the motion data and the shutter time of every frame give the blur the camera's turning causes (turn rate × shutter × focal length of the views, in view pixels). A keyframe blurred by more than 1.5 px is swapped for the calmest frame within ±0.25 s, if that one blurs at least a third less and scores at least 15 % sharper; only that one frame is decoded. This catches blur that lasts a few seconds, which the comparison with the keyframes around it misses: on a daylight walk it found 5 keyframes over 1.5 px that the comparison did not, and swapped 3 (1.8–3.2 px → 0.2–0.6 px). Below about 1 px the motion data cannot tell frames apart (compression decides), from 1 px on it orders them well (Spearman −0.77). `colmap/views.json` keeps each frame's predicted blur as `blur_px`.
- **Every frame:** decodes the whole video and keeps the sharpest of N candidates per output frame (spread evenly over the time to the next output frame). Any frame rate, roughly real time to decode.
- **By movement:** chooses frames from the whole video by how the camera moved (Osmo 360: orientation and accelerometer for every video frame): *Per second* frames per second of walking, none while standing still, one per **30°** of turning (an ordinary camera: 15°) so every view still overlaps the same view of the neighbouring frame, never closer than half a walking step; the sharpest frame within ±0.2 s of each moment is kept. It adds frames during very fast turns. It decodes the whole video, so it is as slow as *Every frame*, and frames between keyframes are stored with less detail: on a 32 s test stretch it took 27 frames instead of 32 and placed all of them, but the poses matched the camera's orientation to 0.7° instead of 0.1° with keyframes, and it took 4:50 instead of 4:00 min.
- **Auto** (default): keyframes up to the keyframe rate (1 per second, or every 2nd keyframe at 0.5), every frame above that. With the camera's motion data, keyframes taken while standing still are left out: one stays when, since the last kept one, the camera walked for at least half the usual gap (the accelerometer shakes by 0.15–0.3 g while walking, under 0.05 g while standing, even while turning on the spot) or turned 30°. A 132 s walk in a park: 109 frames instead of 133. **Frames in turns:** where the camera turned more than 30° between two kept keyframes (15° for an ordinary camera), frames are added in between, split so that no step turns more than that; each is the sharpest frame within ±0.15 s of its moment, decoded just there from the keyframe before it. In a fast turn the points COLMAP can follow from one frame to the next dropped from 4,000–5,000 to 1,200–1,900 per frame at 1 keyframe per second; the added frames keep every view overlapping the one before, at the speed of keyframes elsewhere. They are marked `"turn": true` in `colmap/views.json`. On a 32 s stretch with standing and fast turns: 25 frames instead of 32, all placed, poses within 0.2° of the camera's orientation (0.1° with every keyframe), 3:01 instead of 4:00 min.

**Sharpness** is the variance of the Laplacian on a half-size grey copy, in the centre of each used lens and only where the mask keeps. Half size matters: on a test texture, a 4 px motion blur still scored 91 % of the sharp value on a 1/8 copy (what earlier versions used), but 36 % on a half-size one. The mask matters because you and the pole move with the camera and always look sharp. Scores compare frames of one run only.

The pinhole remap tables are computed on a 4-pixel grid and interpolated (identical within OpenCV's 1/32-pixel map precision) and reused when you run again with the same views and mask.

## Colour

**Frames → Colour profile of the recording.** The Osmo 360 stores in every recording whether it was filmed in D-Log M or with normal colours (DJI metadata field 2.4.1: 19 for D-Log M, empty for normal colours; checked on two firmware versions). When an Osmo 360 recording is opened, the matching choice is selected and the note below says what the file was recorded with; choosing something that does not fit shows a warning. An own .cube LUT is left as it is. For other cameras and ordinary videos nothing is chosen automatically, because the same field may mean something else there.

| Choice | For | What happens |
|---|---|---|
| D-Log M → Rec.709 (DJI LUT) | D-Log M recordings (chosen for them automatically) | DJI's official *Osmo 360 D-Log M to Rec.709* LUT is applied. The tool downloads it from DJI once (1 MB); it is not part of this repository because DJI states no licence for passing it on. |
| Normal colours | recordings with the normal colour profile (**recommended**) | nothing is converted |
| D-Log M, keep flat | grading later yourself | nothing is converted |
| Own .cube LUT | anything else | your LUT is applied |

The choice also tells the brightness correction how the pixel values encode light (flat D-Log M versus finished colours). Command line: `--colour auto|dji|normal|dlog` (`auto`, the default, does the same as the app and falls back to the DJI LUT when the file does not say), or `--lut file.cube`.

## Brightness correction

Two switches under **Frames**, both on by default:

- **Even out exposure and white balance.** The Osmo 360's auto exposure changes the shutter a lot during a walk (4.3 stops across the test file), so the same wall comes out brighter or darker depending on where the camera was pointing. The OSV metadata records ISO, shutter and white balance for every frame and lens. The tool brings every frame to the median exposure of the chosen range, at most ±2 stops. **White balance:** auto white balance moves as well (5084–6236 K in the test file) and shifts the colour of the same spot with it. Per mired (1,000,000 / kelvin) the camera's white moves, red and blue each move about 0.017 stops against green, opposite ways; green stays. That was fitted on 380,000 pairs of observations of the same COLMAP points in a D-Log M walk (161–197 mired), half the points for the fit, the other half to check it. Each frame's colour is brought to the median white balance of the range, at most 40 mired away: further off, the camera may have followed a real change of light, like walking indoors, and nothing was fitted there. Checked on finished exports with DJI's LUT against 1.4.0, on COLMAP points seen at 10 mired or more apart: on the stretch it was fitted on (720 points) red/green differed by 4.7 levels between frames instead of 5.1, blue/green by 6.3 instead of 6.8; on another stretch of the walk (11,000 points) by 4.9 instead of 5.5 and 4.9 instead of 5.2. Points seen at the same white balance stayed as they were (2.7 and 3.5). That is about a fifth of the extra difference those points show; the rest has other causes, so locking the white balance in the camera is still better. When a recording is opened, the switch is set from its metadata: on if the exposure or the white balance changes, off if both stay the same. It can be changed afterwards. The note under the switch then says how much they changed; the [recording check](#recording-check) says to lock them in the camera's PRO mode for the most even colours.
- **Match back lens to front lens.** Both lenses are exposed identically, yet they differ by a few percent (optics and processing, not exposure), and which one is brighter varies between recordings: the back lens came out 5.7 % brighter in one test file and 3.6 % darker in another. The tool compares the two lenses pixel by pixel in the narrow strip both see, leaves out frames where the two views of the strip do not line up (something close to the camera sits in a different place for each lens), smooths over the last frames and limits it to 0.8–1.25. When the first frame cannot be measured, nine small keyframes spread over the range give the start value. Checked on COLMAP points both lenses saw (fixed exposure, 614 points): 5.7 % before, under 1 % after.

DJI does not publish the D-Log M curve. For flat D-Log M the corrections are applied in linear light using DJI's published **D-Log** curve as an approximation (White Paper on D-Log and D-Gamut, 2017). With DJI's LUT or your own on a D-Log M recording, the exposure is evened out **before** the LUT, on the D-Log M values: on the log part of the curve a stop is a fixed step (0.0773), which FFmpeg adds per lens, frame and colour channel (the white balance as a step for red and blue). Measured on COLMAP points seen at 0.6 stops or more apart, the same point then differed by 7.1 levels between frames, against 8.6 with the earlier correction after the LUT and 11.2 uncorrected (4.3 between frames of the same exposure). The lens match works on the finished colours with a 2.4 gamma, as both corrections do for footage filmed with normal colours.

**Precision.** Full-size frames stay at 16 bit until the LUT and the conversion to RGB are done, so the LUT works on the 10-bit values (until 1.3.0 FFmpeg rounded them to 8 bit first: colours off by 1 level on average and up to 60 at colour edges). The JPEGs keep the full colour resolution (4:4:4), 12–18 % larger than with the usual half. The preview is not corrected.

## Lens model

The Osmo 360 calibration stored in the OSV metadata (`fx, fy, cx, cy, k1..k4` per lens) uses

```
r = f · (θ + k1·θ² + k2·θ³ + k3·θ⁴ + k4·θ⁵)
```

and **not** the odd-power OpenCV fisheye form. The OpenCV form folds back before 90° on this camera. This form lines both lenses up at the seam. Each lens is used out to about 93° from its axis. The two lenses are treated as back to back (180° about the vertical axis). COLMAP refines the small offset between them in bundle adjustment.

If a file has no readable calibration, the tool falls back to a generic equidistant model and says so in the header.

## Trainer command templates

Under **Programs** you can edit how the trainers are started. Placeholders: `{exe}` `{data}` `{out}` `{steps}` `{half}` (half the steps) `{maxres}` (Brush `--max-resolution`, from the Training resolution setting). Defaults:

```
brush:     {exe} {data} --with-viewer --total-steps {steps} --export-every {half} --export-path {out} {maxres}
lichtfeld: {exe} -d {data} -o {out} -i {steps} --mask-mode ignore --train
```

Both programs change their flags between releases. If a trainer complains, run it with `--help` and adjust the template.
