#!/bin/bash
set -eu
APP="$HOME/Applications/LinkDownloader Mac.app"
DIR="$(cat "$APP/Contents/Resources/install-path")"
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
core.preload()
print('Upstream core import: PASS')
print('No account, URLs or personal paths included.')
PY
