#!/bin/zsh
set -e
cd "$(dirname "$0")"
if [[ -x .venv/bin/python ]]; then
  .venv/bin/python launch_workbench.py
else
  python3 launch_workbench.py
fi
