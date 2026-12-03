@echo off
rem Windows launcher: double-click.
rem First start: installs Python if needed (winget), sets up the Python environment and
rem downloads missing programs (ffmpeg, COLMAP, Brush). Later starts only check and start the app.
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto :tools

call :findpy
if defined PY goto :venv
where winget >nul 2>nul
if errorlevel 1 goto :nopython
echo Installing Python 3.12 with winget ...
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
call :findpy
if not defined PY goto :nopython

:venv
echo First start: setting up the Python environment ...
"%PY%" -m venv .venv
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 goto :failed

:tools
rem install missing programs (does nothing when everything is there)
".venv\Scripts\python.exe" -m osv2splat.install --quiet-if-done

rem one line on purpose: an update may replace this file while it runs, and cmd reads a script
rem line by line, so nothing after the server may come from a later line
".venv\Scripts\python.exe" -m osv2splat.server & pause & exit /b 0

:findpy
set "PY="
for %%V in (313 312 311 310) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
)
if defined PY exit /b 0
for /f "usebackq delims=" %%P in (`py -3 -c "import sys; sys.version_info >= (3, 10) and print(sys.executable)" 2^>nul`) do set "PY=%%P"
if defined PY exit /b 0
for /f "usebackq delims=" %%P in (`python -c "import sys; sys.version_info >= (3, 10) and print(sys.executable)" 2^>nul`) do set "PY=%%P"
exit /b 0

:nopython
echo Python 3.10 or newer is required: https://www.python.org/downloads/
echo Tick "Add python.exe to PATH" during installation, then start this file again.
pause
exit /b 1

:failed
echo Setup failed. Is there an internet connection? Check the messages above.
if exist ".venv" rmdir /s /q .venv
pause
exit /b 1
