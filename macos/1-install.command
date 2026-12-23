#!/bin/bash
# LinkDownloader Mac preview 1. Installs only into user directories; no sudo.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
ROOT="$PWD"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo 'This preview requires native Apple Silicon macOS (not Rosetta).'; exit 1
fi
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
echo 'LinkDownloader Mac Preview 1 (upstream 2.9.2, GPL-3.0, unofficial)'
echo 'This installs a private Python environment, and an app in ~/Applications.'
echo 'It downloads dependencies from PyPI. FFmpeg and Deno must be available.'
echo 'No sudo, no operating-system security settings will be changed.'
echo 'First time setup may take several minutes.'
echo
PY=''
for candidate in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 "$HOME/.local/bin/python3.12" "$HOME/.local/bin/python3.13" "$(command -v python3.12 || true)" "$(command -v python3.13 || true)" /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /usr/bin/python3; do
  if [[ -n "$candidate" && -x "$candidate" ]] && "$candidate" -c 'import platform,sys; assert platform.machine()=="arm64" and (3,12)<=sys.version_info[:2]<=(3,13)' >/dev/null 2>&1; then
    PY="$candidate"; break
  fi
done
if [[ -z "$PY" ]]; then
  echo 'Native Python 3.12 or 3.13 is missing. Recommended: brew install python@3.12'
  echo 'Use official python.org macOS installer if you do not use Homebrew.'
  exit 1
fi
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  echo 'FFmpeg / FFprobe not found. If Homebrew is installed, run: brew install ffmpeg deno'
  exit 1
fi
"$PY" -c 'import subprocess,shutil; p=shutil.which("ffmpeg"); assert p; subprocess.run([p,"-version"],check=True,stdout=subprocess.DEVNULL)'
if ! command -v deno >/dev/null; then
  if command -v node >/dev/null || command -v bun >/dev/null; then
    echo 'Note: Deno not found, but Node/Bun is available for YouTube JS challenges.'
  else
    echo 'Optional: brew install deno (YouTube needs JS; upstream can download a verified runtime on demand).'
  fi
fi
DEST="$HOME/Library/Application Support/LinkDownloader Mac"
APPS="$HOME/Applications"
APP="$APPS/LinkDownloader Mac.app"
if [[ -e "$APP" || -L "$APP" ]]; then
  if [[ ! -f "$APP/Contents/Resources/linkdownloader-mac-preview.marker" ]]; then
    echo "An unrelated app already exists: $APP. Aborting without modifying it."; exit 1
  fi
fi
read -r -p 'Install this preview now? [y/N] ' answer
[[ "$answer" == y || "$answer" == Y ]] || exit 0
if [[ ! -f SHA256SUMS.txt ]]; then
  echo 'SHA256SUMS.txt is missing. Please download and extract the release preview ZIP (not GitHub Source code ZIP), or build it with: python3 macos/package_preview.py'
  exit 1
fi
echo 'Checking package integrity…'
/usr/bin/shasum -a 256 -c SHA256SUMS.txt >/dev/null
mkdir -p "$DEST/versions" "$APPS"
VERSION_DIR="$(mktemp -d "$DEST/versions/preview1.XXXXXXXX")"
BUNDLE=''
committed=0
cleanup() {
  if [[ "$committed" != 1 ]]; then
    echo "Install incomplete. Old app kept. Staging files: $VERSION_DIR"
    [[ -z "$BUNDLE" ]] || echo "Staged app: $BUNDLE"
  fi
}
trap cleanup EXIT
/bin/cp -R app macos LICENSE README.md README-MAC.md requirements-macos.txt notices "$VERSION_DIR/"
"$PY" -m venv "$VERSION_DIR/venv"
"$VERSION_DIR/venv/bin/python" -m pip install --disable-pip-version-check -r "$VERSION_DIR/requirements-macos.txt"
"$VERSION_DIR/venv/bin/python" -m pip check
echo 'Checking native architecture, core imports and Qt…'
(cd "$VERSION_DIR" && "$VERSION_DIR/venv/bin/python" -c '
import platform
assert platform.machine()=="arm64"
import yt_dlp, curl_cffi, PySide6.QtWidgets
from app import core, config
from macos import window
assert config.ffmpeg_dir(), "FFmpeg / ffprobe unavailable"
core.preload()
print("PASS: arm64, Qt, yt-dlp and upstream parsing core imported")
')
# Create a macOS app bundle after all dependency checks pass.
BUNDLE="$(mktemp -d "$APPS/.linkdownloader-mac.XXXXXXXX")"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>LinkDownloaderMac</string>
<key>CFBundleIdentifier</key><string>org.linkdownloader.community.macpreview</string>
<key>CFBundleName</key><string>LinkDownloader Mac</string>
<key>CFBundleDisplayName</key><string>LinkDownloader Mac</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
printf '%s\n' "$VERSION_DIR" > "$BUNDLE/Contents/Resources/install-path"
printf '%s\n' 'unofficial GPL macOS preview 1' > "$BUNDLE/Contents/Resources/linkdownloader-mac-preview.marker"
cat > "$BUNDLE/Contents/MacOS/LinkDownloaderMac" <<'LAUNCH'
#!/bin/bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
BASE="$(cd -- "$(dirname -- "$0")/../Resources" && pwd)"
IFS= read -r DIR < "$BASE/install-path"
LOG="$HOME/Library/Application Support/LinkDownloader Mac/Data/logs"
umask 077
mkdir -p "$LOG"
cd -- "$DIR"
exec "$DIR/venv/bin/python" "$DIR/macos/launcher.py" > "$LOG/launch.log" 2>&1
LAUNCH
chmod 755 "$BUNDLE/Contents/MacOS/LinkDownloaderMac"
/usr/bin/plutil -lint "$BUNDLE/Contents/Info.plist"
# Keep older launcher rather than delete; fail safely if moving the replacement fails.
OLD=''
if [[ -e "$APP" ]]; then
    OLD="$APPS/LinkDownloader Mac.previous.$(date +%Y%m%d-%H%M%S)"
    [[ ! -e "$OLD" ]] || exit 1
    mv "$APP" "$OLD"
fi
if ! mv "$BUNDLE" "$APP"; then
    [[ -z "$OLD" ]] || mv "$OLD" "$APP"
    exit 1
fi
committed=1
echo "Installed: $APP"
echo 'Open from Finder > Go > Home > Applications, or drag the app to Dock.'
echo 'If it fails, launch log is in ~/Library/Application Support/LinkDownloader Mac/Data/logs/launch.log.'
