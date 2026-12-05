# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

## 1.2.0-beta.9 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.8.

- **Command line picks the colour too.** `--colour auto` (now the default) reads the colour
  profile from an Osmo 360 recording like the app does, and falls back to the DJI LUT when the
  file does not say.
- **Documentation** for everything new since 1.1.0: matching and its cost, time estimates and
  timings (and how to share them), the queue, the 3D view and the colour profile read from the
  file ([docs/DETAILS.md](docs/DETAILS.md)); the README mentions the new tools and no longer asks
  to pick the colour profile by hand.
- The smoke test now also checks the pair count, the estimates and how they learn, the time
  left, reading the colour profile and the queue's project folders.

## 1.2.0-beta.8 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.7.

- **Better estimates for large, textured scenes on an NVIDIA GPU.** From a run of 918 images of a
  furnished room on an RTX 3060: mapping was estimated five times too short, the pose check about
  half. The estimate for that run is now within seconds of the real 1 h 14 min. The model export
  at the end now grows with the number of images.

## 1.2.0-beta.7 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.6.

- **3D view of the model.** The new **3D** button (once a project has a COLMAP model) shows the
  points in their photo colours and the camera path, with a small sign per camera for where it
  looked. Drag to turn, Shift-drag to move, scroll to zoom, double-click to reset. Click a camera
  to see its frame and time; **Show in preview** jumps there in the video.
- **Queue.** **Add to queue** (next to Run) keeps the current recording, range, mask and settings
  and runs Frames and COLMAP for it after the runs before it, one at a time, also with the page
  closed and after a restart. Every entry gets its own project folder (`_2`, `_3`, … when the
  folder is taken). The **Queue** window shows each entry's status and estimated time, and has
  Pause/Resume. Cancelling a queued run pauses the queue. Training stays a separate step.
- The **Run log** button no longer turns red after every run: FFmpeg's command line contains
  "-v error" and was counted as an error.

## 1.2.0-beta.6 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.5.

- **Time left while a run is going.** The run box at the bottom now says when the run will be
  done, e.g. *Running · 1 min · finishes in ~2 min (21:41)*. It starts from the estimate and
  adapts as the run goes: a step that ran slower or faster than planned moves the rest of that
  stage along, matching is worked out again with the keypoints the images really have, and the
  running step counts its own progress more the further it is. The number counts down smoothly
  instead of jumping when COLMAP reports in blocks. It replaces the time left shown per stage.

## 1.2.0-beta.5 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.4.

- **Matching estimate for real scenes.** Matching time grows with the square of the keypoints
  per image, and the earlier GPU speed came from dark test clips with few of them: *Every pair*
  on 918 images of a furnished room took about 70 minutes on an RTX 3060, where the estimate said
  3–4. Estimates now assume a textured scene, so dark or plain scenes finish sooner than shown.
- Each run stores how many keypoints its images had (also shown under *Features* in **Timings**),
  so what a computer learns is not thrown off by dark or plain recordings.

## 1.2.0-beta.4 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.3.

- **Colour chosen from the recording.** The Osmo 360 stores in the file whether it recorded in
  D-Log M or with normal colours. When you open a recording, **Colour** now switches to the
  matching choice by itself: *D-Log M → Rec.709 (DJI LUT)* for D-Log M, *Normal colours* otherwise.
  The note below says what the file was recorded with, and warns when the choice does not match.
  An own .cube LUT is left as it is. Other cameras and ordinary videos work as before.
- **Hint for ghosts.** Under **Matching**: if the splat shows ghosts or doubled objects, try
  *Every pair*. The help (ⓘ) explains why: *Video pairs* never compares the front lens with the
  back lens a few frames apart, or a place you walk past twice.

## 1.2.0-beta.3 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.2.

- **Better time estimates on a computer's first run.** The built-in speeds now come from measured
  runs: an M1 MacBook Air (CPU) and a Ryzen 7 5800X with an RTX 3060 (COLMAP on the GPU). Mapping
  was estimated up to 30 times too long before; first estimates are now within about a third of
  the real time on both computers.
- What a computer has already learned from its own runs stays valid when the built-in speeds
  change.
- The **Timings** window says how to share a report: **Copy**, then on GitHub **Issues → New
  issue → Timing report**.

## 1.2.0-beta.2 – pre-release

Beta for testing, from the `beta/motion-frames` branch. Includes everything from 1.2.0-beta.1.

- **Time estimate before Run.** Under **Run these stages** the app now shows how long Frames and
  COLMAP will take with the current settings, e.g. *Frames under a minute, COLMAP 22–46 min*. It
  counts what the run will do (video frames to decode, images, image pairs to match) and uses
  built-in speeds for CPU and GPU. After every finished run it learns how fast this computer
  really is, step by step, and the estimate gets closer. Mapping is shown as a wider range,
  because it sometimes has to run twice.
- **Run timings.** After a run, the new **Timings** button shows how long each step took
  (Frames, Features, Matching, Mapping, Pose check) with the amounts it worked on and the
  computer's hardware (CPU, RAM, GPU, driver). **Copy** puts it on the clipboard to compare
  computers; the same text is saved as `timings.txt` in the project folder.
- **Matching menu shows the cost.** *Every pair* now says how much longer it takes than *Video
  pairs* for the current settings (e.g. ~36× for 1,090 images), with the pair counts below it.
  The gap grows with the square of the image count.

## 1.2.0-beta.1 – pre-release

Beta for testing, from the `beta/motion-frames` branch. The normal download stays on 1.1.0 until
this is finished.

- **No frames while standing still.** With the camera's motion data (Osmo 360), **Frame source →
  Auto** leaves out the keyframes taken while you stood still: the same spot adds nothing, and it
  saves COLMAP time (a 132 s walk in a park: 109 frames instead of 133; a 32 s stretch: 25 instead
  of 32, all placed, 3 instead of 4 minutes). Walking and standing are
  told apart by the accelerometer (walking shakes it by 0.15–0.3 g, standing under 0.05 g, even
  while turning on the spot); a keyframe stays when the camera turned 30° since the last one.
- **By movement** (new frame source, `--frame-source motion`): frames chosen from the whole video
  by how the camera moved: *Per second* while walking, none while standing, one per 30° of
  turning (an ordinary camera: 15°), the sharpest near each moment. For very fast turns. Slower
  than keyframes, and the frames between keyframes are a little softer: on a test walk it placed
  every image, but its poses matched the camera's orientation to 0.7° instead of 0.1°.

## 1.1.0 – 2026-12-03

- **Pose check after COLMAP**, so no frame with a wrong pose ends up as an offset in the splat
  (on by default: **COLMAP → Check camera poses and points**, or `--no-pose-check`). Every frame
  is checked against:
  - the orientation the camera recorded itself, where the file has it (Osmo 360 and other DJI
    cameras; GoPro and phones with Google's motion data are read but not tested on real files).
    Orientation data that does not match COLMAP is not used;
  - the camera path: jumps off it and back, breaks between two parts of the model, and frames far
    from where their neighbours put them;
  - how many of COLMAP's points hold it, and how far they miss it;
  - how sharp it is compared with the frames around it;
  - with an Osmo 360 recording also gravity, which shows a model that bends over the walk.

  Wrong frames are placed again on their own against the rest of the model and removed if they
  stay wrong; the smaller part of a broken or bent model is removed (up to a third of the frames,
  otherwise a warning). Removed images and masks move to `images_removed/` with the reason for each
  in `removed_frames.txt`; running COLMAP again puts them back. Ordinary videos get every check
  their file allows.
- **Down is down:** when the recording holds the camera's orientation levelled by gravity
  (Osmo 360), the model is turned so that gravity points along +y (COLMAP's convention) and the
  first frame looks along +z. Points, cameras and the PLY turn together. Also with the pose check
  switched off.
- **Point clean-up before training:** points that miss their images, have unsure depth, lie far
  from any other or right next to the camera are removed; the poses stay as they are.
- **Pose check report:** the **Pose check** button next to *Run log* shows a top view of the walk
  and the points, with every frame the check changed and why. It also opens for an existing
  project.
- **Update from the app:** click the version number at the bottom right and choose a newer
  `roundworks-<version>.zip`; Roundworks installs it and restarts, and puts the old version back
  if the new one does not start. From this version on; to get here from 1.0.0, unzip once by hand.
- **macOS install from Terminal:** one command downloads the latest release, checks it, unpacks
  it to `~/Roundworks` and starts it, without the macOS malware warning. The zip instructions now
  describe *Open Anyway* in System Settings (right-click → Open no longer works from macOS 15 on).
- The **Run log** button stands out more and counts new messages while the log is closed.
- Command line: `python -m osv2splat.posecheck PROJECT` checks a project made before.

## 1.0.0 – 2026-12-03

First public release.

- Open a DJI Osmo 360 `.OSV` (or an ordinary video), paint one mask, and get undistorted pinhole views,
  masks and COLMAP camera poses, ready for Brush or LichtFeld Studio.
- Uses the factory lens calibration and the exposure data stored in the recording; no stitching.
- Runs locally in the browser on macOS and Windows and installs FFmpeg, COLMAP and Brush itself,
  checking every download against its published checksum.
