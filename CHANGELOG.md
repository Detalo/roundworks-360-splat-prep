# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

## 1.1.0-beta.6 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished.

- **Update from the app.** Click the version number at the bottom right, choose a newer
  `roundworks-<version>.zip`, and Roundworks checks it, installs it and restarts; no unzipping into
  the folder by hand. The old version is kept as a backup and comes back by itself if the new one
  does not start. Settings, programs and projects stay. Works from this version on; to get here
  from 1.0.0, unzip once by hand.
- The Windows launcher keeps the server call on one line, so an update can replace it while it runs.

## 1.1.0-beta.5 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished.

- **Pose check report.** A **Pose check** button next to *Run log* opens a top view of the walk
  and the points: every frame on the camera path, marked where the check placed it again
  (with a line from where it was), removed it, or kept it although it did not fit, and a list
  with the reason for each. Removed points can be shown in red. It also opens for an existing
  project folder.
- **Point clean-up before training.** Points that miss their images by more than 2 px, whose
  depth is unsure (rays meet at under 2°), that lie far from any other point, or right next to
  the camera are removed from `sparse/0`; the poses stay exactly as they are. On an Osmo 360
  walk this removed about 16 % of the points, on a drone video about 7 %.
- **Blurred frames.** A frame less than half as sharp as the frames around it is removed
  (within the same limits as other single frames).
- The switch is now called **COLMAP → Check camera poses and points**.

## 1.1.0-beta.4 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished.

- **Weakly held frames.** For every frame the pose check now counts the 3D points that hold it and
  measures how far they miss it. A frame held by fewer than 20 % of a normal frame's points, or
  missed by more than 3 px, is placed again and removed if it stays that way. This works for every
  video, also without orientation data: on a real Osmo 360 run it found the same wrongly turned
  frame as the orientation check (held by 8 % of the usual points).
- **Bent models.** The Osmo 360's orientation is levelled by gravity, which does not drift. Mapped
  through every frame into COLMAP's model, "up" stays put unless the model bends over the walk. A
  stretch leaning more than 2° away from the rest is removed (up to a third of the frames,
  otherwise only a warning). Real Osmo 360 models lean less than 1°.
- After frames are placed again, the points are added again before they are checked a second time.

## 1.1.0-beta.3 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished.

- **Ordinary videos get the same pose check.** Every video is searched for orientation data the
  camera recorded: DJI cameras (`djmd`), GoPro (`gpmd`: CORI orientation, or the gyro) and phones
  or 360 cameras that write Google's Camera Motion Metadata (`camm`). If there is some, and it
  matches COLMAP, frames are checked against it like an Osmo 360 recording; otherwise the check
  uses the camera path only. Tested on Osmo 360 and DJI O4 recordings (the O4 stores no
  orientation); GoPro and CAMM follow their published formats and are not tested on real files yet.
- Orientation data that does not match COLMAP (off by more than 1.5° on average) is not used, so
  data read the wrong way can only switch the check off, never remove frames.

## 1.1.0-beta.2 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished.

- **The pose check uses the camera's own orientation.** The Osmo 360 records its attitude for every
  video frame (from its gyro and accelerometer). It agrees with COLMAP to about 0.4°, so a frame
  COLMAP turned more than 2° away is now found, placed again and, if still wrong, removed.
- Frames far from where their neighbours put them in time are placed again as well. They are never
  removed for that alone: the estimate is too rough.
- After frames are placed again or removed, COLMAP adds the 3D points again for the final poses
  (the poses stay exactly as they are), so removing a frame no longer thins out the point cloud.

## 1.1.0-beta.1 – pre-release

Beta for testing, from the `beta/pose-check` branch. The normal download stays on 1.0.0 until
this is finished. Feedback welcome in Discussions or an issue.

- **Pose check after COLMAP.** Follows the camera path in recording order and looks for frames that
  do not fit. A single frame off the path is placed again on its own against the rest of the model;
  if it is still off, it is removed. When the path breaks into two parts, the smaller part is removed
  (up to a third of the frames; beyond that only a warning). Removed images and masks move to
  `images_removed/`, with the reason for each frame in `removed_frames.txt`; running COLMAP again
  puts them back first.
- The check can be switched off: **COLMAP → Check the camera path**, or `--no-pose-check`.
- The **Run log** button stands out more and counts new messages while the log is closed;
  it turns red when one of them is an error.
- **macOS install from Terminal:** one command downloads the latest release, checks its checksum,
  unpacks it to `~/Roundworks` and starts it, without the macOS malware warning
  (`scripts/install-mac.sh`). The zip instructions now describe *Open Anyway* in System Settings,
  as right-click → Open no longer works from macOS 15 on.
- Existing projects can be checked from the command line: `python -m osv2splat.posecheck PROJECT`
  (`--dry-run` only reports).

## 1.0.0 – 2026-12-03

First public release.

- Open a DJI Osmo 360 `.OSV` (or an ordinary video), paint one mask, and get undistorted pinhole views,
  masks and COLMAP camera poses, ready for Brush or LichtFeld Studio.
- Uses the factory lens calibration and the exposure data stored in the recording; no stitching.
- Runs locally in the browser on macOS and Windows and installs FFmpeg, COLMAP and Brush itself,
  checking every download against its published checksum.
