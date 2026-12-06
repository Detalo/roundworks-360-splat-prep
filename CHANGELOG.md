# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

## 1.3.0-beta.13 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.12. Meant as
the last beta before 1.3.0.

- **Debug report.** *Run log → Debug report* saves an anonymous text file of the last run to send in:
  versions, computer, settings, frames, timings, result and the full log. Paths, the recording's
  file name, user and computer names and e-mail addresses are replaced by placeholders. Each run's
  log is now kept in the project (`colmap/run_log.json`), so the report works after a restart too.

## 1.3.0-beta.12 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.11.

- **Frames in fast turns.** With keyframes and the camera's motion data (Osmo 360), Auto now adds
  frames between two keyframes where the camera turned more than 30°, each the sharpest frame near
  its moment, decoded just there. In a fast turn COLMAP lost most of the points it could follow from
  one frame to the next; now every view still overlaps the frame before. The note under *Frame
  source* says how many are added, and the ticks on the timeline show them.
- **COLMAP on older NVIDIA cards.** Pascal and Volta cards (GTX 10 series, Quadro P, Titan V) get
  no GPU code in the tested COLMAP 4.2.1. On Windows the installer now adds COLMAP 4.0.4 next to it,
  the last build that still has it, and features and matching run with it on the GPU; mapping stays
  with 4.2.1 on the CPU. On a Quadro P1000 this halved the COLMAP time (8:08 → 4:30 for 230 images)
  with the same accuracy and more points (25,700 instead of 17,700). Needs NVIDIA driver 576 or newer.
- **Run log, Timings, Queue and the other panels** open over *Run these stages* again; the
  settings' foot stayed on top of them since 1.3.0-beta.9.

## 1.3.0-beta.11 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.10.

- **Time estimates tuned** with the timing reports sent in (RTX 3060 and M1): mapping and the pose
  check took longer than estimated, especially with many images, and with *Every frame* the decoding
  time follows the length of the range (ffmpeg decodes every frame of it). On the M1 runs the estimate
  now matches; on a long RTX 3060 run with many keypoints it is still low, until the computer has
  learned its own speed from a finished run.

## 1.3.0-beta.10 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.9.

- **Blurred keyframes are replaced.** With keyframes (the default up to one frame per second),
  a keyframe less than 70 % as sharp as the keyframes around it now gets a second look: the video
  is decoded for a quarter second on either side, and the sharpest frame there replaces it when it
  is at least 15 % sharper. Turning, a door or a jolt no longer leaves a soft frame in the set.
  Only those spots are decoded, so the speed of keyframes stays (a few seconds per checked
  keyframe with 8K footage).
- **Sharpness is measured more finely.** On a half-size copy instead of 1/8, where a slight motion
  blur hardly showed (a 4 px blur scored 91 % of sharp before, 36 % now), and only where the mask
  keeps: you and the pole move with the camera and always look sharp, so they hid the blur. This
  also improves *Pick sharpest of* and *By movement*.
- The help for *Pick sharpest of* now says how the candidates are spread.

## 1.3.0-beta.9 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.8.

- **Settings in the order of the work.** *Start* and *End* moved to **Source**, next to the
  recording they cut. Colour profile and exposure have their own section, **Picture**.
  *Pick sharpest of* only shows when it applies (every frame decoded).
- **Run these stages stays in view** at the foot of the settings, with the time and disk
  estimate, so what Run will do is always visible.

## 1.3.0-beta.8 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.7.

- **Adding a recording moved to the project folder.** Once the folder holds frames, a choice under
  it reads *Frames already here: Replace them | Add this recording*, where the project's frames are
  shown. It replaces the checkbox under *Run these stages*, which was easy to miss, so frames were
  replaced by mistake.

## 1.3.0-beta.7 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.6.

- **3D view:** moving the model with right-drag or Shift-drag now follows the pointer sideways
  too; it went the other way before.

## 1.3.0-beta.6 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.5.

- **Several recordings in one model.** *Run these stages → Add to the frames already in the
  project*: run the first recording as usual, then open the next one, set its range and mask, tick
  the box and run with the same project folder (`--append`). COLMAP matches all frames together and
  adds the loop search by itself, which ties the recordings to each other; when one cannot be tied
  to the others, the result says so. The pose check checks each recording's path on its own.
- **Features reused.** Running COLMAP again on unchanged images takes over the features found last
  time, so trying another matching option or mapper skips that step.
- **Frames on the timeline.** Ticks above the timeline show the frames a run will take; dashed red
  ones are left out because you stood still there.

## 1.3.0-beta.5 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.4.

- **Auto mask is marked experimental** in the app and the docs: it often misses parts of you,
  so check it before a run.
- **Quality appears by itself** once Brush has finished: the app looks again when you come back to
  it, and every minute for a few hours after training was started with *Measure quality*.
- **Tip about people walking through:** they become see-through ghosts in the splat (README and
  the help for *Start*).
- **Docs:** what works only with `.OSV` files and what with ordinary videos (README); what the
  refined camera rig shows on the Osmo 360 and how it was tested in a splat (DETAILS, Camera rig).

## 1.3.0-beta.4 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.3.

- **Auto mask finds you while the camera wobbles.** Held on a stick, the camera tilts and turns
  against your body with every step, so you did not stay put in the picture and were found only in
  part. With the Osmo 360's own orientation, every frame is now first turned into a level view
  facing the walking direction, where you do stay put; the mask found there is turned back into
  every frame and joined, so it covers you in all of them (a little wider than before). Also finds
  parts of you up to the horizon, and accepts a less exact match.

## 1.3.0-beta.3 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.2.

- **Auto mask.** Next to *Mask below*: finds what moves with the camera (you, the selfie stick)
  because it stays put in the picture while the surroundings pass by, and adds it to the mask.
  Check it by scrubbing and paint or erase where it is off. Needs a recording where you walk.
- **Quality after training.** *Training → Measure quality* has Brush hold back every 8th image and
  render the splat from those cameras at the end; **Quality** shows each photo next to its render,
  the farthest off first, with PSNR. To compare settings on one recording; leave it off for the
  final splat, which then learns from fewer images.
- **Disk space.** The estimate under *Run these stages* also says how much the project will take,
  and warns when the drive is too full.

## 1.3.0-beta.2 – pre-release

Beta for testing, from the `beta/loop-search` branch. Includes everything from 1.3.0-beta.1.

- **Tested program versions.** The installer now installs COLMAP and Brush in the version this
  Roundworks release was tested with (COLMAP 4.2.1, Brush 0.3.0) instead of whatever is newest, so
  a new release of either cannot break a fresh installation. On Apple silicon Macs COLMAP now comes
  from COLMAP's own build in that version, also when Homebrew is installed.
- **Programs shows versions.** Each program lists its installed version next to the tested one,
  and a newer release when GitHub has one (checked at most once a day, with a link). Roundworks
  never installs that one by itself.

## 1.3.0-beta.1 – pre-release

Beta for testing, from the `beta/loop-search` branch. The normal download stays on 1.2.0 until
this is finished.

- **Loop search** (new under **COLMAP → Matching**: *Video pairs + loop search*, `--matcher loop`).
  After the video pairs, COLMAP searches all images for the 50 that look most alike, wherever they
  are in the recording, and compares those too. That ties a place you walked past more than once,
  and what the back lens saw after the front lens, so those views no longer sit slightly apart in
  the model, a common source of doubled objects in the splat. It uses COLMAP's vocabulary tree,
  downloaded once (72 MB) from COLMAP's GitHub release and checked against its checksum. The menu
  shows how much longer it takes than Video pairs; the ghost hint now suggests it before Every
  pair. Not yet tested on a long recording with places walked past twice.

## 1.2.0 – 2026-12-05

**Frames**
- **No frames while standing still.** With the camera's motion data (Osmo 360), **Frame source →
  Auto** leaves out the keyframes taken while you stood still: the same spot adds nothing, and it
  saves COLMAP time (a 132 s walk in a park: 109 frames instead of 133). Walking and standing are
  told apart by the accelerometer; a keyframe stays when the camera turned 30° since the last one.
- **By movement** (new frame source, `--frame-source motion`): frames chosen from the whole video
  by how the camera moved, the sharpest near each moment. For very fast turns; slower than
  keyframes.
- **Colour chosen from the recording.** The Osmo 360 stores whether it recorded in D-Log M or with
  normal colours. **Colour** now switches to the matching choice when a recording is opened, the
  note says what the file was recorded with and warns when the choice does not match. An own .cube
  LUT is left as it is. On the command line, `--colour auto` (the default) does the same.

**COLMAP**
- **Matching shows its cost.** *Every pair* says for the current settings how much longer it takes
  than *Video pairs*, with the pair counts. Its time grows with the square of the image count and
  of the keypoints per image: 918 images of a furnished room took about 70 minutes on an RTX 3060.
  If a splat shows ghosts or doubled objects, the note under **Matching** suggests trying it.

**Time**
- **Time estimate before Run** for Frames and COLMAP, from what the run will do and speeds
  measured on an M1 MacBook Air and an RTX 3060. After every finished run it learns how fast this
  computer is, step by step.
- **Time left while a run goes:** *finishes in ~2 min (21:41)*, adapting as each step finishes.
- **Timings** after a run: each step with its time, the amounts and the computer's hardware.
  **Copy** to share it (on GitHub: **Issues → New issue → Timing report**); the same text is
  saved as `timings.txt` in the project folder.

**Tools**
- **Queue.** **Add to queue** keeps the recording, range, mask and settings and runs Frames and
  COLMAP for it after the runs before it, also with the page closed and after a restart. Every
  entry gets its own project folder; cancelling pauses the queue.
- **3D view** of the COLMAP model: points in their photo colours and the camera path. Drag to
  turn, Shift-drag to move, scroll to zoom; click a camera to jump to that moment in the video.

**Fixes**
- The **Run log** button no longer turns red after every run (FFmpeg's command line contains
  "-v error").

**Documentation:** matching, time estimates and timings, the queue, the 3D view and the colour
profile in [docs/DETAILS.md](docs/DETAILS.md); the README compares Roundworks with the usual
panorama route and lists what it reads from the recording. The smoke test checks the pair count,
the estimates, the time left, the colour profile and the queue's folders.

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
