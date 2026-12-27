#!/usr/bin/env bash
# List every resource whose name matches --prefix, ask once, then delete.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  PYTHON=python
fi
exec "$PYTHON" "$ROOT/scripts/cleanup.py" "$@"
