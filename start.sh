#!/usr/bin/env bash
# Start the local-only demo server. No network access beyond 127.0.0.1.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8000}"
exec python3 server.py --host 127.0.0.1 --port "$PORT"
