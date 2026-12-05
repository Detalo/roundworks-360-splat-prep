# Installation – Roundworks

Roundworks turns an Osmo 360 recording (`.OSV`) into a COLMAP project and can start training a Gaussian splat from it. It runs locally in your browser on **macOS** and **Windows**.

The tool installs most things itself. On the first start it sets up Python and downloads the missing programs. Only what needs a password or a licence is left to you.

## Installed automatically

| | macOS | Windows |
|---|---|---|
| Python 3.10+ | via Homebrew, if present | via `winget` (Python 3.12) |
| numpy, OpenCV | in its own environment `.venv` in the tool folder | same |
| FFmpeg | `brew install ffmpeg` | download from GitHub (BtbN, ~195 MB) |
| COLMAP 4.x | `brew install colmap`; without Homebrew the official download (Apple Silicon, ~80 MB) | official download: **CUDA** build (~395 MB) with an NVIDIA card, otherwise without CUDA (~120 MB) |
| DJI LUT for D-Log M | official *Osmo 360 D-Log M to Rec.709* LUT from DJI (1 MB) | same |
| Brush (training) | official download (~40 MB) to `~/Applications/Brush` | official download (~150 MB) |

On Windows the programs go to `%LOCALAPPDATA%\OSV2Splat\tools`, on the Mac (except Homebrew and Brush) to `~/.osv2splat/tools`. Programs that are already installed are found and not downloaded again.

## Left to you

- **Homebrew (macOS)**, if it is not there yet. Its installer asks for your Mac password, so it can't run automatically. In Terminal:
  ```bash
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  ```
  Without Homebrew the tool still downloads COLMAP and Brush; only FFmpeg is missing then.
- **NVIDIA driver (Windows)**, if the machine has an NVIDIA card: the current driver from nvidia.com. Without an NVIDIA card COLMAP runs on the CPU, and training uses Brush.
- **LichtFeld Studio (Windows/Linux with NVIDIA only, optional):** get the Windows build from [github.com/MrNeRF/LichtFeld-Studio](https://github.com/MrNeRF/LichtFeld-Studio), then enter its path in the app under **Programs**. LichtFeld isn't available on the Mac; Brush trains there.

## macOS

**With Terminal (simplest):** open Terminal (Applications → Utilities) and paste:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Detalo/roundworks-360-splat-prep/main/scripts/install-mac.sh)"
```

It downloads the latest release, checks it against the checksum GitHub publishes, unpacks it to `~/Roundworks` and starts it in the same window. macOS asks no questions, because files fetched this way are not flagged as downloaded from the internet. Running the command again updates an existing installation; settings, the Python environment and projects are kept. To install somewhere else, put `ROUNDWORKS_DIR=/path/to/folder` in front of the command.

**With the zip:**

1. Download `roundworks-<version>.zip` from the [latest release](https://github.com/Detalo/roundworks-360-splat-prep/releases/latest) (under **Assets**), unzip it and put the folder anywhere, e.g. in `Documents`.
2. Double-click `Start Roundworks.command`. macOS says *"Apple could not verify 'Start Roundworks.command' is free of malware"*, because the script is not notarised by Apple. Click **Done**.
3. Open **System Settings → Privacy & Security**, scroll down to *"Start Roundworks.command" was blocked* and click **Open Anyway**, then confirm with your password or Touch ID. This is only needed once. (On macOS 14 and older, right-click the file → **Open** → **Open** does the same.)

**Then, both ways:**

1. A Terminal window shows the setup (a few minutes the first time). Then the tool opens in your browser at `http://127.0.0.1:8790/`.
2. Keep the Terminal window open while you work. Quit with **Ctrl+C** or by closing the window.

After that, a double-click on `Start Roundworks.command` is enough.

## Windows

1. Download `roundworks-<version>.zip` from the [latest release](https://github.com/Detalo/roundworks-360-splat-prep/releases/latest) (under **Assets**), unzip it and put the folder anywhere, e.g. in `Documents\Roundworks`.
2. Double-click **`Start Roundworks.bat`**. If Windows SmartScreen says "Windows protected your PC": **More info → Run anyway**.
3. On the first start:
   - If Python is missing, `winget` installs it (it may ask first).
   - The Python environment is set up (1–2 minutes).
   - FFmpeg, COLMAP and Brush are downloaded (up to ~750 MB, a few minutes depending on your connection).
4. The tool opens in your browser at `http://127.0.0.1:8790/`. Keep the black window open while you work.

**Check the setup:** drag an `.OSV` file onto **`Check setup.bat`**. It shows every program found, the graphics card, which video decoder works for the file and how fast it is. If it says `FAIL` anywhere, pass that output on.

**Update Roundworks:** click the version number at the bottom right of the app and choose the newer `roundworks-<version>.zip`; it installs and restarts itself.

**Reinstall or update programs:** run `Install programs.bat`. It installs COLMAP and Brush in the version this Roundworks release was tested with; a newer Roundworks release brings newer tested versions. To install them again, delete the folder `%LOCALAPPDATA%\OSV2Splat\tools` first. **Programs** in the app shows the installed and tested versions, and when a newer one is out.

## Without the start script (both systems)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt     # Windows: .venv\Scripts\python.exe
.venv/bin/python -m osv2splat.install                   # install missing programs
.venv/bin/python -m osv2splat.server                    # start the tool
```

`python -m osv2splat.install --dry-run` only shows what would be installed, without downloading anything.

## Before you film

For splats, film with the camera's **normal colour profile**, not D-Log M. Normal colours come out of the camera finished and consistent from one recording to the next. D-Log M has to be converted first, is noisier in dark areas, and the brightness correction can only approximate its curve. In the app, choose **Colour profile → Normal colours**. For D-Log M recordings the DJI LUT is preselected and loaded automatically.

Also: walk through the space while filming, don't stand still. Without movement COLMAP can't work out depth.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Python 3.10 or newer is required" | Install Python from python.org, tick "Add python.exe to PATH", run the start script again. |
| Setup stops | Check your internet connection. Delete the `.venv` folder in the tool folder and start again. |
| A program isn't found | Enter its path in the app under **Programs** and click **Save programs**. |
| COLMAP fails on the GPU | The tool automatically continues on the CPU. To make it permanent: **COLMAP → Compute on → CPU only**. |
| Port 8790 is in use | The tool takes the next free port and opens it in the browser. |
