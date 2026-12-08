#!/usr/bin/env bash
# Start a local static HTTP server for this workspace (localhost only).
# Usage: bash scripts/serve.sh [port]
set -euo pipefail
PORT="${1:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "Serving ${ROOT} at http://127.0.0.1:${PORT}/index.html"
echo "Press Ctrl-C to stop."
if command -v python3 >/dev/null 2>&1; then
  exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "${ROOT}"
elif command -v python >/dev/null 2>&1; then
  exec python -m http.server "${PORT}" --bind 127.0.0.1 --directory "${ROOT}"
else
  echo "python3 not found; you can also run: npx --yes serve -l ${PORT} ${ROOT}" >&2
  exit 1
fi
