#!/usr/bin/env bash
# Start the Pure Translate (macOS / Linux).
# Dry run unless you pass --allow-push.
set -euo pipefail
cd "$(dirname "$0")"

PY=./.venv/bin/python
if [ ! -x "$PY" ]; then
  echo "Creating virtualenv..."
  python3 -m venv .venv
  "$PY" -m pip install -U pip --quiet
  "$PY" -m pip install -e ".[dev]" --quiet
fi

if ! "$PY" -c 'import pure_translate' 2>/dev/null; then
  echo "Installing the console into the virtualenv..."
  "$PY" -m pip install -e ".[dev]" --quiet
fi

if [ ! -f web/dist/index.html ]; then
  echo "Building the UI (one-off, needs Node)..."
  ( cd web && { [ -d node_modules ] || npm install --no-audit --no-fund; } && npm run build )
fi

command -v git >/dev/null || echo "warning: git is not on PATH - this will not work"
command -v gh  >/dev/null || echo "warning: gh is not on PATH - pull requests will be unavailable"

export PYTHONUTF8=1
exec "$PY" -m pure_translate "$@"
