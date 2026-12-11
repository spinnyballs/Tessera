#!/usr/bin/env sh
# One-command launcher for Tessera Studio (macOS / Linux).
# Finds Python 3.10+, then hands off to studio/launch.py, which checks Node.js and
# ngspice, installs/builds what is missing, starts the daemon and opens the browser.
# Usage: ./tessera-studio.sh [--port 8000] [--no-browser] [--rebuild] [--check] [--slow-sim [SECONDS]]
set -eu
cd "$(dirname "$0")"

for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 &&
     "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    exec "$py" studio/launch.py "$@"
  fi
done

echo "[tessera] ERROR: Python 3.10+ is required but was not found on PATH." >&2
echo "[tessera] Install it from https://www.python.org/downloads/ or your package manager." >&2
exit 1
