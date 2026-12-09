# Roundworks

**Masked frames and COLMAP poses from 360° video, ready for Brush and LichtFeld Studio.**

Roundworks does the groundwork for a Gaussian splat. You open a DJI Osmo 360 recording (`.OSV`), paint over yourself, and get a project folder that [Brush](https://github.com/ArthurBrussee/brush) or [LichtFeld Studio](https://github.com/MrNeRF/LichtFeld-Studio) can train a splat from. It runs locally in your browser on macOS and Windows.

![Roundworks with an Osmo 360 recording open: both fisheye lenses side by side, the ten camera views outlined, and everything below the horizon masked](docs/images/mask.jpg)

Built for 360° footage. Ordinary videos from a phone or action cam work too.

## Why not just export a 360° panorama?

The usual route is: stitch the video into an equirectangular panorama, cut it into cube faces, and hand those to COLMAP. Every step of that costs something:

- **Stitching** blends two lenses that sit a few centimetres apart. Close to the camera that leaves seams and ghosting, and COLMAP is told the panorama came from a single point, which it didn't.
- **The panorama** is a resampled image: detail gets stretched near the poles and softened everywhere else before COLMAP ever sees it.
- **Your exposure and white balance change** during a walk, so the same wall comes out brighter or darker, warmer or cooler from frame to frame.

Roundworks skips the panorama:

| | The usual route | Roundworks |
|---|---|---|
| **Input** | A panorama stitched in DJI Studio and exported | The `.OSV` itself: both fisheye images, nothing stitched |
| **Lens geometry** | One imagined centre for both lenses | The **factory calibration of each lens**, stored by DJI in the file |
| **Image quality** | Resampled twice: into the panorama, then into cube faces | Resampled once, straight from the fisheye into undistorted views; **16-bit colours** until the JPEG, which keeps full colour resolution |
| **COLMAP** | Loose images, each placed on its own | A **camera rig**: every view of a moment moves together, and only views that look in similar directions are matched |
| **Mask** | Per image, or none | **One mask** for the whole recording, in the layout Brush reads |
| **Exposure** | Brightness jumps as the auto exposure changes | Evened out with the **ISO, shutter and white balance recorded in the file**, before DJI's LUT; the back lens matched to the front |
| **Colour** | Picked by hand | D-Log M or normal colours **read from the file** |
| **Wrong poses** | Show up as doubled walls in the splat | Found by comparing every pose with the **camera's own orientation**, then placed again or removed |
| **Orientation** | Whatever COLMAP chose | Levelled by **gravity**: down is down in the trainer |

## What else it reads from the recording

An `.OSV` stores more than the picture. For every video frame the camera records its exposure, its colour profile and its own orientation, and Roundworks uses all of it:

- **Colour profile:** D-Log M or normal colours is read from the file, and D-Log M is converted with DJI's own LUT, at 16 bit, so the LUT gets every shade of the 10-bit video.
- **Exposure:** the ISO and shutter of every frame even out the auto exposure. With DJI's LUT this happens on the D-Log M values before the conversion, where every stop is the same step: the same point then differs by 7 levels between frames instead of 11. The white balance the camera chose for every frame evens out part of its colour shift as well. The back lens is matched to the front where both lenses see the same, leaving out frames with something close to the camera there.
- **Standing still:** the accelerometer shows when you stopped walking. Those frames add nothing and are left out, which saves COLMAP time.
- **Pose check:** every camera position COLMAP works out is compared with the orientation the camera measured itself (they agree to about 0.2°). A frame placed wrongly is placed again or removed, and breaks in the path or a bent model are found before they turn into doubled walls in the splat.
- **Gravity:** the finished model is turned upright, so down is down in the trainer.
- **Keyframes:** decoding only the video's keyframes makes the Frames stage about four times faster. A blurred keyframe is swapped for the sharpest frame next to it.
- **Turning blur:** the motion data and the shutter time give the blur each keyframe gets from the camera turning. A keyframe blurred by more than 1.5 px is swapped for the calmest frame within a quarter of a second, if that one is clearly sharper.
- **Fast turns:** where the camera turned more than 30° between two keyframes, frames are added in between, so COLMAP can still follow every view through the turn.

COLMAP's result is checked too: an implausible camera rig is solved again with the factory geometry, a model that falls apart is retried with the other mapper, a step that fails on the GPU runs again on the CPU, and doubtful points are removed before training.

**Recording check:** when you open a recording, Roundworks checks what the file says about it (resolution, colour profile, exposure and white balance, noise, blur from turning, how much you walked) and says what to film differently next time, then shows what it set up from the file. **How to film for a splat** lists the camera settings and habits that matter most, for the next recording. **Quality:** Quick test, Standard or Best set frames, views, image size, matching and training in one go.

## Built for long sessions

- **Time estimate before you start**, learned from every run on your computer, and the time left while it runs.
- **Queue:** line up several recordings or parts of one and let them run one after another, e.g. overnight.
- **Several recordings in one model:** add the next recording to a project's frames; COLMAP ties them together with its loop search.
- **3D view** of the camera path and point cloud; click a camera to jump to that moment in the video.
- **Timings** per step with your hardware, to compare computers.
- **Debug report** of the last run to send in when something goes wrong: versions, computer, settings, timings and the full log, with paths, file names and user and computer names left out.
- **One-click setup:** Python, FFmpeg, COLMAP and Brush are installed in the versions Roundworks was tested with and checked against their published checksums; updates install from the release zip inside the app.

## How it works

1. **Open** an `.OSV` file. The lens calibration stored in the file is used, so nothing has to be stitched or calibrated.
2. **Mask** yourself and anything else that moves with the camera. One mask applies to every frame.
3. **Frames:** sharp frames are picked and turned into undistorted pinhole views.
4. **COLMAP** works out where the camera was for every frame.
5. **Train** in Brush or LichtFeld Studio. Roundworks can start them for you.

Before you click **Run**, the app estimates how long Frames and COLMAP will take; while it runs, it shows when it will be done. **Add to queue** lines up several recordings or ranges to run one after another, e.g. overnight. Afterwards, **3D** shows the camera path and point cloud, and **Timings** how long each step took.

![After a run: 290 images from 29 frames, all placed by COLMAP in four minutes, with buttons for the pose check, the 3D view and the timings, and to open the project folder or start training](docs/images/result.jpg)

## Installation

**macOS:** paste this into Terminal. It downloads the latest release, checks it, puts it in `~/Roundworks` and starts it:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Detalo/roundworks-360-splat-prep/main/scripts/install-mac.sh)"
```

Or download `roundworks-<version>.zip` from the [latest release](https://github.com/Detalo/roundworks-360-splat-prep/releases/latest) (under **Assets**), unzip it and double-click `Start Roundworks.command`. macOS then says it could not check the file for malware, because the script is not notarised by Apple: open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** (only needed once).

**Windows:** download the zip from the [latest release](https://github.com/Detalo/roundworks-360-splat-prep/releases/latest), unzip it and double-click `Start Roundworks.bat`.

The first start installs everything that is missing (Python, FFmpeg, COLMAP, Brush) and opens the app at `http://127.0.0.1:8790/`. Step-by-step guide: [INSTALLATION.md](INSTALLATION.md).

**Updates:** download the newer `roundworks-<version>.zip`, click the version number at the bottom right of the app and choose the zip. Roundworks installs it and restarts; settings, projects and the installed programs are kept. (Also possible: run the Terminal command again on macOS, or unzip the release over the old folder.)

## Tips

- **1–2 frames per second** is plenty at walking speed.
- **Film with the normal colour profile**, not D-Log M. Roundworks reads from the file which profile you used and picks the matching colour setting by itself.
- Walk through the space while filming: positions and depth need movement.
- **People walking through the picture become see-through ghosts** in the splat, because they are in a different place in every frame. Film when nobody passes, or leave those stretches out with the time range.
- Every setting has a small **i** next to it that explains what it does.

## What you get

A project folder with the images (`images/`), the masks (`masks/`) and the COLMAP model (`sparse/0/`). Open it in Brush or LichtFeld Studio, or let Roundworks start the training.

![Four undistorted views from one frame (up, front, right, down); the masked area, where the person filming would be, is shown in dark red](docs/images/views.jpg)

## Osmo 360 recordings and ordinary videos

Ordinary videos from a phone or action cam work too, but much of what Roundworks does comes from what the Osmo 360 stores in its `.OSV` files. These only work with them:

| | `.OSV` (Osmo 360) | Ordinary video |
|---|---|---|
| Lens | factory calibration of both lenses, ten undistorted views per frame | one view per frame; COLMAP estimates the lens |
| Camera rig in COLMAP | yes | no |
| Lenses (both, front, back) and view layout | yes | – |
| Mask below the horizon, **Auto mask** (experimental) | yes | paint the mask by hand |
| Exposure and white balance evened out, back lens matched to front | yes, from ISO, shutter and white balance in the file | – |
| Colour profile read from the file | yes | – (normal colours are chosen) |
| Recording check | all points, with the camera's settings | source, resolution, length |
| Frames taken while standing still left out | yes, from the accelerometer | – |
| Frame source *By movement* | yes | only with the camera's motion data (GoPro, phones with Google's format; not tested) |
| Pose check against the camera's own orientation | yes | only with motion data (not tested) |
| Bent model found, model levelled by gravity | yes | – |

Everything else works for both: keyframe decoding, the pose check of the camera path and the points, all matching options including the loop search, time estimates, the queue, the 3D view, timings and quality.

## Limitations

- **Cameras:** DJI Osmo 360 `.OSV` files. Other 360° cameras (Insta360 `.insv`, GoPro Max) are not supported; ordinary single-lens videos work, but COLMAP has to estimate their lens, which is less exact.
- **Systems:** macOS on Apple silicon and Windows. Intel Macs are untested. Linux is not supported yet.
- **Speed:** on a Mac, COLMAP runs on the CPU only. 30 frames × 10 views take about 3–5 minutes on an M1; long recordings take much longer. The app shows an estimate for your settings before you start, and learns from every run how fast your computer is. On Windows, COLMAP uses an NVIDIA GPU of the Turing generation or newer (GTX 16, RTX 20 and later); on older cards (Pascal, Volta, driver 576+) the installer adds COLMAP 4.0.4 for GPU features and matching; anything older runs on the CPU.
- **Training on a Mac:** Brush only; LichtFeld Studio needs an NVIDIA GPU.
- **Movement:** standing still or turning on the spot gives COLMAP no depth. Walk through the space.

Something not working? [Open an issue](https://github.com/Detalo/roundworks-360-splat-prep/issues/new/choose) with the log from the app. Questions and results are welcome in [Discussions](https://github.com/Detalo/roundworks-360-splat-prep/discussions).

---

How it works in detail (GPU use, camera rig, colour and brightness correction, lens model, command line): [docs/DETAILS.md](docs/DETAILS.md).

## Licence

[MIT](LICENSE). Roundworks ships none of the programs it uses. They are downloaded from their official sources on your computer (or installed by you) and keep their own licences:

| Software | Used for | Licence |
|---|---|---|
| [FFmpeg](https://ffmpeg.org) ([Windows builds by BtbN](https://github.com/BtbN/FFmpeg-Builds)) | decoding the video | GPL |
| [COLMAP](https://colmap.github.io) | camera poses | BSD |
| [Brush](https://github.com/ArthurBrussee/brush) | training | Apache-2.0 |
| [LichtFeld Studio](https://github.com/MrNeRF/LichtFeld-Studio) (optional) | training | GPL-3.0 |
| [NumPy](https://numpy.org), [OpenCV](https://opencv.org) (via pip) | image processing | BSD / Apache-2.0 |
| DJI *Osmo 360 D-Log M to Rec.709* LUT | colour conversion | DJI's terms, downloaded from DJI |

Roundworks is an independent project, not affiliated with or endorsed by DJI. DJI and Osmo are trademarks of SZ DJI Technology Co., Ltd.
