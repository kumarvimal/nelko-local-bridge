#!/bin/sh
set -eu
bridge_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$bridge_dir"
if [ ! -x .venv/bin/nelko-bridge ]; then
  printf '%s\n' 'Install the application into .venv with pip or uv (see README.md).' >&2
  exit 1
fi
if [ "$(uname -s)" = Darwin ] && command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i .venv/bin/nelko-bridge start "$@"
fi
exec .venv/bin/nelko-bridge start "$@"
