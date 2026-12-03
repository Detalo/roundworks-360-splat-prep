# Changelog

Notable changes to Roundworks. The version number is shown at the bottom right of the app.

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
