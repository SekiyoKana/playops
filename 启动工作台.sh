#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python launch_workbench.py
else
  exec python3 launch_workbench.py
fi
