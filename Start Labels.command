#!/bin/zsh
set -eu
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  print 'First install dependencies here with: uv sync'
  read -r '?Press Return to close.'
  exit 1
fi
exec caffeinate -i .venv/bin/python bridge.py
