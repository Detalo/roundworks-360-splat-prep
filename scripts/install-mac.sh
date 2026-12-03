#!/bin/bash
# Roundworks for macOS, installed from Terminal:
#
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Detalo/roundworks-360-splat-prep/main/scripts/install-mac.sh)"
#
# - downloads the latest release from GitHub and checks it against the SHA-256 GitHub publishes
# - unpacks it into ~/Roundworks (an existing folder is updated; settings, .venv and projects stay)
# - then runs "Start Roundworks.command" in this window
# Files fetched this way carry no quarantine flag, so macOS does not ask whether to trust them.
#
# Optional: ROUNDWORKS_DIR=/other/folder to install elsewhere, ROUNDWORKS_NO_START=1 to only install.
set -euo pipefail

REPO="Detalo/roundworks-360-splat-prep"
DEST="${ROUNDWORKS_DIR:-$HOME/Roundworks}"

fail() { echo "Error: $*" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || fail "this installer is for macOS. On Windows, use the zip from the releases page."

echo "Looking up the latest Roundworks release ..."
JSON="$(curl -fsSL -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/releases/latest")" \
  || fail "could not reach GitHub. Check your internet connection."

# JSON is read with JavaScript for Automation, which every Mac has (no Python or jq needed)
read -r TAG URL DIGEST < <(osascript -l JavaScript -e '
  function run(argv) {
    const r = JSON.parse(argv[0]);
    const a = (r.assets || []).find((x) => /^roundworks-.*\.zip$/.test(x.name));
    if (!a) return "";
    return [r.tag_name, a.browser_download_url, (a.digest || "").replace(/^sha256:/, "")].join(" ");
  }' "$JSON") || true
[ -n "${URL:-}" ] || fail "the latest release has no roundworks-<version>.zip."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Downloading Roundworks $TAG ..."
curl -fL --progress-bar -o "$TMP/roundworks.zip" "$URL" || fail "the download failed."

if [ -n "${DIGEST:-}" ]; then
  GOT="$(shasum -a 256 "$TMP/roundworks.zip" | cut -d' ' -f1)"
  [ "$GOT" = "$DIGEST" ] || fail "the download does not match GitHub's checksum. Nothing was installed."
  echo "Checksum OK."
else
  echo "GitHub publishes no checksum for this file; skipping the check."
fi

ditto -x -k "$TMP/roundworks.zip" "$TMP/unpacked"
SRC="$(find "$TMP/unpacked" -mindepth 1 -maxdepth 1 -type d | head -1)"
[ -f "$SRC/Start Roundworks.command" ] || fail "the release zip looks different than expected."

[ -e "$DEST" ] && echo "Updating $DEST ..." || echo "Installing to $DEST ..."
mkdir -p "$DEST"
ditto "$SRC" "$DEST"   # copies over the old version; files that exist only in $DEST are kept
chmod +x "$DEST/Start Roundworks.command"
echo "Roundworks $TAG is in $DEST. Later, start it with a double-click on 'Start Roundworks.command'."

if [ -z "${ROUNDWORKS_NO_START:-}" ]; then
  echo
  exec "$DEST/Start Roundworks.command"
fi
