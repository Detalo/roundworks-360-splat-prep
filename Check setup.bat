@echo off
rem Setup check. Drag an .OSV file onto this file to also test video decoding on this PC.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Start "Start Roundworks.bat" once first, so Python is set up.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m osv2splat.check %1
pause
