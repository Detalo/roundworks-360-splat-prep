@echo off
rem Install or update the programs Roundworks uses (ffmpeg, COLMAP, Brush).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Start "Start Roundworks.bat" once first, so Python is set up.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m osv2splat.install
pause
