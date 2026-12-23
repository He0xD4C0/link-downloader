#!/bin/bash
set -eu
APP="$HOME/Applications/LinkDownloader Mac.app"
INSTALL_PATH_FILE="$APP/Contents/Resources/install-path"
if [[ ! -f "$INSTALL_PATH_FILE" ]]; then
  echo "LinkDownloader Mac is not installed at $APP."
  exit 1
fi
DIR="$(cat "$INSTALL_PATH_FILE")"
if [[ ! -x "$DIR/venv/bin/python" ]]; then
  echo "Installed Python environment is missing: $DIR/venv/bin/python"
  exit 1
fi
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$DIR"
"$DIR/venv/bin/python" - <<'PY'
import platform, sys, shutil
from importlib.metadata import version
from app.config import ffmpeg_dir
from app import core
print('Architecture:', platform.machine())
print('macOS:', platform.mac_ver()[0])
print('Python:', sys.version.split()[0])
for name in ('yt-dlp','PySide6-Essentials','curl-cffi'):
    print(name, version(name))
print('FFmpeg / FFprobe:', 'Found' if ffmpeg_dir() else 'Missing')
print('Deno:', 'Found' if shutil.which('deno') else 'Not found (on-demand download possible)')
print('Node:', 'Found' if shutil.which('node') else 'Not found')
print('Bun:', 'Found' if shutil.which('bun') else 'Not found')
core.preload()
print('Upstream core import: PASS')
print('No account, URLs or personal paths included.')
PY
