#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export FLEET_DATA_DIR="${FLEET_DATA_DIR:-$PWD/data}"
export NOTEBOOKLM_HOME="$FLEET_DATA_DIR/notebooklm"
export FASTMCP_HOME="$FLEET_DATA_DIR/fastmcp" FASTMCP_CHECK_FOR_UPDATES=off
export TMPDIR="$FLEET_DATA_DIR/tmp/web-launcher"
export UV_CACHE_DIR="$PWD/.runtime/uv-cache"
mkdir -p "$TMPDIR"
if [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python -B desktop_launcher.py --server-only --knowledge "$@"
else
  exec uv run --frozen --extra ecosystem python -B desktop_launcher.py --server-only --knowledge "$@"
fi
