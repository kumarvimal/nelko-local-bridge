#!/bin/sh
set -eu
bridge_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$bridge_dir"
if [ ! -x .venv/bin/python ]; then
  printf '%s\n' 'Install dependencies first with: uv sync --frozen' >&2
  exit 1
fi
if [ "$(uname -s)" = Darwin ] && command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i .venv/bin/python -u bridge.py "$@"
fi
exec .venv/bin/python -u bridge.py "$@"
