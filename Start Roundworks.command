#!/bin/bash
# macOS launcher: double-click in Finder. Downloaded as a zip, macOS blocks it the first time:
# System Settings > Privacy & Security > Open Anyway. scripts/install-mac.sh avoids that.
# First start: sets up Python (via Homebrew if needed), then installs missing programs
# (ffmpeg, COLMAP, Brush). Later starts only check and start the app.
cd "$(dirname "$0")" || exit 1

find_python() {
  for c in python3.13 python3.12 python3.11 python3.10 python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}

if [ ! -x .venv/bin/python ]; then
  PY="$(find_python)"
  if [ -z "$PY" ]; then
    BREW="$(command -v brew || ls /opt/homebrew/bin/brew /usr/local/bin/brew 2>/dev/null | head -1)"
    if [ -n "$BREW" ]; then
      echo "Installing Python with Homebrew ..."
      "$BREW" install python@3.12 && PY="$(find_python)"
    fi
  fi
  if [ -z "$PY" ]; then
    echo "Python 3.10 or newer is needed and Homebrew is not installed."
    echo "Install Homebrew from https://brew.sh (it asks for your password), then start this file again:"
    echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
    read -r -p "Press Return to close." _; exit 1
  fi
  echo "First start: setting up the Python environment with $PY ..."
  "$PY" -m venv .venv && .venv/bin/python -m pip install --quiet --upgrade pip && .venv/bin/python -m pip install --quiet -r requirements.txt || {
    echo "Setup failed. Is there an internet connection?"; rm -rf .venv; read -r -p "Press Return to close." _; exit 1; }
fi

# install missing programs (does nothing when everything is there)
.venv/bin/python -m osv2splat.install --quiet-if-done

exec .venv/bin/python -m osv2splat.server
