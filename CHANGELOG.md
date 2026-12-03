# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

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
