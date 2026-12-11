#!/usr/bin/env bash
# 一键浏览器核验：若 8123 没有服务则临时启动静态服务，
# 然后依次执行 HTTP 资源检查与 Chrome 无头核验。
# 用法：bash scripts/verify-browser.sh [port]
set -euo pipefail

PORT="${1:-${PORT:-8123}}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="http://127.0.0.1:${PORT}"
SERVER_PID=""
LOG_FILE="$(mktemp -t exposure-lab-http.XXXXXX.log)"

cleanup() {
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
  fi
  rm -f "$LOG_FILE" 2>/dev/null || true
}
trap cleanup EXIT

if ! curl -fsS -o /dev/null --max-time 2 "${BASE}/index.html" 2>/dev/null; then
  echo "静态服务未在 ${BASE} 运行，临时启动 python3 -m http.server …"
  python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT" >"$LOG_FILE" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 40); do
    if curl -fsS -o /dev/null --max-time 1 "${BASE}/index.html" 2>/dev/null; then break; fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "静态服务启动失败，日志：" >&2
      cat "$LOG_FILE" >&2 || true
      exit 1
    fi
    sleep 0.25
  done
fi

echo "== HTTP 资源核验 =="
node "$ROOT/scripts/check-http.mjs" "$BASE"

echo
echo "== Chrome 无头浏览器核验 =="
node "$ROOT/scripts/headless-verify.mjs" "$BASE"
