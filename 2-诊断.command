#!/bin/bash
set -e
cd -- "$(dirname -- "$0")"
exec /bin/bash macos/2-diagnose.command
