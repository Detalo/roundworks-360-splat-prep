# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

## 1.6.0-beta.3 – pre-release

- **Close** in the recording check: leaves it at either step, to set everything yourself, without
  going through *Next* first. Like Esc, it keeps the settings as they are; only *Done* applies the
  suggested range.

## 1.6.0-beta.2 – pre-release

**Up and down**
- **Levelling has its own limit.** The model is turned upright by the camera's gravity data. So far
  that only happened when the orientation data matched COLMAP to 1.5° in the median, the limit the
  pose check uses to judge single frames. A walk filmed with the camera tilted at the start could
  miss it by a little and stay tilted, in one case by 81°. Levelling now only needs 4°, and the
  frames must agree on where up is to 2°: an error in the orientation data turns every frame the
  same way, so the levelling stays right where judging single frames would not. The pose check
  itself keeps 1.5°. On that walk (median 1.70°), the model is now turned upright by 80.9°, the
  frames agreeing to 1.0°.
- **Set floor** in the 3D view, for models that come out tilted anyway (no gravity data, or data
  that does not match): click three points on the floor, far apart, and the model turns so that the
  floor is level and down, the first frame looking ahead. Roundworks fits the floor through the
  model's points around the clicks, so a click that lands on a chair leg does not tilt it; a plane
  with more than a fifth of the model below it is refused, and so are three points on a line. The
  message says how far the model turned.
  **Undo floor** puts the model back as COLMAP left it, and the next COLMAP run starts fresh. A
  splat trained before has to be trained again to follow. On the tilted walk, the floor clicked
  in the 3D view came out 2.6° from gravity.

## 1.6.0-beta.1 – pre-release

**Mask**
- **Two masks: one for the splat, a wider one for COLMAP.** COLMAP only needs to stay off what moves
  with the camera; the trainers should lose as little of the picture as possible. The mask is now
  written twice. The trainers get the painted mask, as before. COLMAP gets it grown by a margin, plus
  whatever is painted for COLMAP only, and the images are no longer blacked out there.
- **Mask margin** (new under **COLMAP**, `--colmap-margin`, 3° by default, 0 = one mask as before):
  how much more COLMAP ignores around the mask. A mask that misses you by a little still keeps
  COLMAP off you, and the trainers lose nothing around it. Measured in each view, so it is the same
  angle everywhere.
- **Paint for COLMAP only.** The mask tools have a second layer, **COLMAP only** (switch with
  **C**): sky, water, trees in the wind, a busy road. COLMAP finds no points there, the splat still
  gets these areas. It shows as a light cross-hatch with a thin dark line where COLMAP's mask ends,
  the margin included; the mask stays dark with its red rim. Each layer is saved per recording,
  and **Clear mask** clears the layer you paint on. *Mask below* and *Auto mask* go into the mask.
  Command line: `--mask-colmap` (an equirectangular PNG, white = keep).
- The view chips say how much of each view COLMAP keeps when that differs, and the log says how much
  of the views the trainers and COLMAP see. A view is still skipped only by the mask, never by the
  COLMAP-only layer. Sharpness and lens matching use COLMAP's mask.
- On a 20 s stretch of a park walk (mask below 45°, the tree tops painted for COLMAP only), all
  220 images were registered with and without the second mask (16,950 against 16,904 points). The
  training masks stayed byte for byte the same. The images changed a little, because sharpness and
  lens matching now look inside COLMAP's mask: the back lens's correction moved by up to 6 % on a
  few frames, and one frame added in a turn was taken 0.23 s later.

## 1.5.0 – 2026-12-09

**Easier to use**
- **Recording check.** A newly opened recording is checked first, in two steps. **Material:** what
  the file says about the recording, each point marked good, could be better, or a problem, with
  what to film differently next time: lens calibration, resolution, length, colour profile,
  exposure and white balance (locked or automatic, and how much they changed), noise (the ISO most
  of the time), blur from turning (the share of keyframes blurred by more than 1.5 px, worked out
  from the camera's motion data and the shutter time, and how fast the fastest turns were) and
  movement (how much of the time you walked, from the accelerometer). Plain videos get source,
  resolution and length; a 2:1 export is flagged, with a pointer to the `.OSV`. It reads only what
  the file records and decodes no video, so it takes a second or two. **Settings:** what was set up
  from the file, changeable in place: the quality level, the colour conversion and the evening out
  of exposure and white balance, with the time estimate under them. Then the range, with an offer
  to leave out standing still at the start and end of a walk (not yet seen on a real recording),
  and the mask: **Mask below the horizon** masks in one click when nothing is painted yet. The
  **Check** button in the bar opens it again and counts the points to improve; it can be switched
  off for every recording that opens. It replaces the ⓘ details popover: everything the file
  records is now at the foot of the first step.
- **Quality levels.** One switch under Source: **Quick test** (a frame every 2 s, 3 views per lens
  at 1200 px, 7,000 training steps at 1024 px: to see within minutes whether a recording works),
  **Standard** (as before) or **Best** (9 views per lens at 2000 px and the loop search; COLMAP
  takes several times longer). It sets frames per second, views, image size, matching, training
  steps and training resolution; change one of them yourself and no level is marked. Best stays on
  keyframes, so the Frames stage stays fast. **Reset settings** puts every setting back to how
  Roundworks starts, apart from the recording, project folder, range, colours and trainer.
- **How to film for a splat.** A short list of camera settings (8K, normal colours, shutter 1/500 s
  or faster, ISO and white balance locked), how to walk, light and length. From the empty preview
  and from the recording check.
- **Why Run is off.** A line under the stages says why: no stage ticked, no project folder, no
  recording open, the Recording field naming another file, or fewer than 3 frames in the range.
- **Tidier settings.** COLMAP and Training fold away (folded at first), Frames, Picture and Views
  can be folded too; a folded section shows in one line what is set, or a warning from it. The
  colour profile tip and the advice to lock exposure and white balance moved into the recording
  check, and the switch is called **Even out exposure and white balance**.

**Colours**
- **White balance is evened out too.** The Osmo 360 records the white balance it chose for every
  frame, and with auto white balance it moves during a walk (5084–6236 K in a test file), shifting
  the colour of the same spot with it. **Even out exposure and white balance** now takes that shift
  out as well: red and blue are each moved by 0.017 stops per mired against green, towards the
  median white balance of the range (at most 40 mired). The strength was fitted on 380,000 pairs of
  observations of the same COLMAP points in a D-Log M walk. With DJI's LUT it is done before the
  LUT, with the exposure. On another stretch of the same walk, points seen at 10 mired or more
  apart differed in colour 6–10 % less between frames (red/green 5.5 → 4.9 levels, blue/green
  5.2 → 4.9); points seen at the same white balance stayed as they were. A modest gain: most of the
  colour difference between such frames has other causes, so locking the white balance in the
  camera is still better. Recordings with a fixed white balance are not touched, and the switch
  now also turns on by itself when only the white balance changes. Checked on D-Log M; normal
  colours get the same correction, not yet checked on a recording.

**Fixes**
- **The Mac launcher starts again after installing or updating.** The release zips of 1.0.0, 1.3.0
  and 1.4.0 were built on Windows with Windows line endings, and macOS refused to start
  `Start Roundworks.command` (`/bin/bash^M: bad interpreter`). The zip now keeps the files as
  committed, and the release script stops if a shell script has Windows line endings. If 1.4.0
  does not start on your Mac, install 1.5.0 with the Terminal command, or run
  `perl -pi -e 's/\r$//' ~/Roundworks/"Start Roundworks.command"` once.

## 1.4.0 – 2026-12-09

**Colours**
- **Colours stay precise until the end.** FFmpeg turned the 10-bit video into 8 bit right after
  decoding, so DJI's LUT (and your own) worked on rounded D-Log M values. Full-size frames now stay
  16-bit until the LUT and the conversion to RGB are done. On an 8K D-Log M keyframe the colours were
  off by 1.0 level on average and by up to 60 at colour edges; now by at most 1. Normal colours gain
  too (0.6 → 0.3 on average). The previews keep the fast way. Frames take a little longer:
  27 → 29 s for 32 frames of 8K D-Log M with NVDEC on a Quadro P1000.
- **Images keep the full colour resolution.** The JPEGs now store colour for every pixel (4:4:4)
  instead of one colour per 2 × 2 pixels. Colour edges stay crisp; the files get 12–18 % larger,
  which the disk space estimate counts.

**Exposure and lenses**
- **Exposure is evened out before the LUT.** With DJI's LUT or your own, the exposure correction
  works on the D-Log M values, before the conversion, instead of on the finished colours. The
  finished colours follow the LUT's tone curve, not the plain gamma the correction assumed, so it
  took out only about a third of the change. Measured on COLMAP points of a recording whose
  exposure moved by 2.6 stops: a point seen in frames 0.6 stops or more apart differed in colour by
  11.2 levels without correction, 8.6 with the old one and 7.1 now (4.3 is the floor, between frames
  of the same exposure). Frames take no longer. Normal colours and flat D-Log M stay as they were.
- **Steadier lens matching.** The back lens is compared with the front pixel by pixel in the strip
  both lenses see, instead of comparing the two strips' medians, and frames where the two views of
  the strip do not line up are left out: something close to the camera sits in a different place
  for each lens. Such frames gave ratios of 1.8 to 2.4 and pulled the correction of a table-top
  recording to the 25 % limit; it now corrects 5–7 % there, and the value moves half as much from
  frame to frame. On a recording with fixed exposure, the back lens 5.7 % brighter than the front
  on 614 COLMAP points both lenses saw, the remaining difference after matching stays within ±1 %.
- **Lens matching from the first frame.** When the first frame's strip cannot be measured, nine
  small keyframes spread over the range give the start value (about 4 s, only then). Those frames
  used to get the 25 % limit.
- The log said "darker" when the back lens came out brighter, and the other way round. The help
  text no longer says the back lens is always the darker one: which lens is brighter varies
  between recordings.

**Frames**
- **Keyframes blurred by turning are swapped.** With the camera's motion data and shutter time
  (Osmo 360), the blur each keyframe gets from the camera turning is worked out: turn rate × shutter
  × focal length, in pixels of the views. A keyframe blurred by more than 1.5 px is swapped for the
  calmest frame within ±0.25 s, if that one blurs a third less and its sharpness score is at least
  15 % higher. Only that one frame is decoded. Until now a keyframe was only swapped when it was
  clearly less sharp than the keyframes around it, which misses blur that lasts a few seconds.
  Measured on every frame of three recordings: once the blur differs by a pixel or more, the motion
  data orders frames by sharpness well (Spearman −0.77); below that, compression decides. On a
  daylight walk (shutter 1/250 to 1/5000 s) the old rule found none of the 5 keyframes over 1.5 px;
  3 are now swapped (blur 1.8–3.2 px → 0.2–0.6 px). At 1/640 s and faster nothing changes. The same
  walk at 1/100 s, as indoors or in the evening, would put 80 % of the keyframes over 1.5 px, with
  a frame at 0.9 px (median) within a quarter of a second. Each frame's predicted blur is kept in
  `colmap/views.json` as `blur_px`.

## 1.3.0 – 2026-12-07

**Matching**
- **Loop search** (new under **COLMAP → Matching**: *Video pairs + loop search*, `--matcher loop`).
  After the video pairs, COLMAP searches all images for the 50 that look most alike, wherever they
  are in the recording, and compares those too. That ties a place you walked past more than once,
  and what the back lens saw after the front lens, so those views no longer sit slightly apart in
  the model, a common source of doubled objects in the splat. It uses COLMAP's vocabulary tree,
  downloaded once (72 MB) and checked against its checksum. It costs time: 444 images on an
  RTX 3060 took 4½ minutes more than Video pairs alone, so use it where you came back to a place.
- **Several recordings in one model.** Once the project folder holds frames, *Frames already here:
  Replace them | Add this recording* adds the next recording to them (`--append`). COLMAP matches
  all frames together and adds the loop search by itself, which ties the recordings to each other;
  when one cannot be tied to the others, the result says so. The pose check checks each
  recording's path on its own.
- **Features reused.** Running COLMAP again on unchanged images takes over the features found last
  time, so trying another matching option or mapper skips that step.
- **COLMAP on older NVIDIA cards.** Pascal and Volta cards (GTX 10 series, Quadro P, Titan V) get
  no GPU code in COLMAP 4.2.1. On Windows the installer adds COLMAP 4.0.4, the last build that has
  it: features and matching run with it on the GPU, mapping with 4.2.1 on the CPU. On a Quadro P1000
  this halved the COLMAP time (8:08 → 4:30 for 230 images) with the same accuracy. Needs NVIDIA
  driver 576 or newer.

**Frames**
- **Blurred keyframes are replaced.** A keyframe less than 70 % as sharp as the keyframes around it
  gets a second look: the video is decoded for a quarter second on either side, and the sharpest
  frame there replaces it when it is at least 15 % sharper. Only those spots are decoded, so
  keyframes stay fast.
- **Frames in fast turns.** With keyframes and the camera's motion data (Osmo 360), Auto adds frames
  between two keyframes where the camera turned more than 30°, each the sharpest near its moment.
  In a fast turn COLMAP lost most of the points it could follow from one frame to the next; in a
  test the turn's frames went from 1,200–1,700 to 2,100–4,900 points each.
- **Sharpness is measured more finely**: on a half-size copy instead of 1/8 (a 4 px motion blur
  scored 91 % of sharp before, 36 % now), and only where the mask keeps, so you and the pole no
  longer hide the blur. This also improves *Pick sharpest of* and *By movement*.
- **Frames on the timeline.** Ticks above the timeline show the frames a run will take; dashed red
  ones are left out because you stood still there.

**Mask**
- **Auto mask** (experimental), next to *Mask below*: finds what moves with the camera (you, the
  selfie stick), also while the camera wobbles on the stick, using the Osmo 360's orientation.
  It often misses parts of you, so check it by scrubbing before a run.

**Training**
- **Quality after training.** *Training → Measure quality* has Brush hold back every 8th image and
  render the splat from those cameras; **Quality** shows each photo next to its render, the farthest
  off first, with PSNR. It appears by itself once Brush has finished. To compare settings on one
  recording; leave it off for the final splat.

**App**
- **Settings in the order of the work.** *Start* and *End* sit under **Source**; colour profile and
  exposure have their own section, **Picture**; *Pick sharpest of* shows only when it applies.
- **Run these stages stays in view** at the foot of the settings, with the time and disk estimate.
- **Disk space.** The estimate also says how much the project will take, and warns when the drive
  is too full.
- **Time estimates tuned** with the timing reports sent in (RTX 3060 and M1).
- **Debug report.** *Run log → Debug report* saves an anonymous text file of the last run to send
  in: versions, computer, settings, frames with their sharpness, timings, result and the full log.
  Paths, the recording's file name, user and computer names and e-mail addresses are replaced by
  placeholders. Each run's log is kept in the project (`colmap/run_log.json`) for it.

**Programs**
- **Tested program versions.** The installer installs COLMAP and Brush in the version this release
  was tested with (COLMAP 4.2.1, Brush 0.3.0) instead of whatever is newest. On Apple silicon Macs
  COLMAP comes from COLMAP's own build in that version.
- **Programs shows versions:** installed, tested, and a newer release when GitHub has one (checked
  at most once a day). Roundworks never installs that one by itself.

**Fixes**
- **3D view:** moving the model with right-drag or Shift-drag follows the pointer sideways too.

**Documentation:** what works only with `.OSV` files and what with ordinary videos, a tip about
people walking through (they become see-through ghosts), the camera rig, the loop search, several
recordings, the debug report and the older NVIDIA cards in the README and
[docs/DETAILS.md](docs/DETAILS.md). The smoke test covers the new frame choice, sharpness, the
debug report's anonymisation and the older-card check.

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
