#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [ -x "$ROOT/.venv/bin/python" ]; then
  exec "$ROOT/.venv/bin/python" "$ROOT/launch_folio.py" "$@"
elif command -v python3 >/dev/null 2>&1; then
  exec python3 "$ROOT/launch_folio.py" "$@"
else
  exec python "$ROOT/launch_folio.py" "$@"
fi
