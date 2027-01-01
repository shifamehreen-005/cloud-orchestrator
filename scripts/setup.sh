#!/usr/bin/env bash
# Check tools and login, set the project, write .env, ask before enabling APIs.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  PYTHON=python
fi
exec "$PYTHON" "$ROOT/scripts/setup_cloud.py" "$@"
