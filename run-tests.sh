#!/usr/bin/env zsh
# One-shot local verification: build assets, start server, run Node E2E tests,
# then stop the server. Everything stays on 127.0.0.1; no network access.
set -euo pipefail

PORT="${1:-8123}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

echo "== 1/3 build deterministic synthetic assets =="
python3 -I tools/build_assets.py

echo "== 2/3 start static server on 127.0.0.1:${PORT} =="
python3 -I server/server.py "$PORT" &
SERVER_PID=$!
trap 'kill "${SERVER_PID}" 2>/dev/null || true' EXIT

# Wait until the stats endpoint answers (max ~5s).
for _ in {1..50}; do
  if curl -fsS "http://127.0.0.1:${PORT}/__stats" >/dev/null 2>&1; then
    break
  fi
  sleep 0.1
done

echo "== 3/3 run Node end-to-end tests against the real server =="
BASE_URL="http://127.0.0.1:${PORT}" node tests/node-runner.mjs
