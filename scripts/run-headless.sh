#!/usr/bin/env bash
# 无头执行 tests/browser-tests.html：本地起服务 -> 本地浏览器 --dump-dom
# -> 检查 9/9 通过。仅连接 127.0.0.1，不安装任何东西。
# 找不到本地浏览器时以退出码 2 跳过（人工打开测试页等价）。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8765}"

CHROME=""
for candidate in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
  "$(command -v google-chrome 2>/dev/null || true)" \
  "$(command -v chromium 2>/dev/null || true)" \
  "$(command -v chromium-browser 2>/dev/null || true)"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    CHROME="$candidate"
    break
  fi
done
if [ -z "$CHROME" ]; then
  echo "SKIP: 未找到本地 Chrome/Chromium/Edge，请人工打开 tests/browser-tests.html"
  exit 2
fi

TMP_PROFILE="$(mktemp -d)"
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  rm -rf "$TMP_PROFILE"
}
trap cleanup EXIT

python3 -I -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT" \
  >/dev/null 2>&1 &
SERVER_PID=$!

for _ in $(seq 1 50); do
  if curl -sf "http://127.0.0.1:${PORT}/index.html" -o /dev/null; then
    break
  fi
  sleep 0.1
done

DOM="$("$CHROME" --headless=new --disable-gpu --no-first-run \
  --user-data-dir="$TMP_PROFILE" --virtual-time-budget=8000 \
  --dump-dom "http://127.0.0.1:${PORT}/tests/browser-tests.html")"

if printf '%s' "$DOM" | grep -q '9/9 项通过' \
   && ! printf '%s' "$DOM" | grep -q 'class="fail"'; then
  echo "PASS: 浏览器真实 DOM 测试 9/9 通过（$CHROME）"
else
  printf '%s\n' "$DOM"
  echo "FAIL: 浏览器测试存在失败项"
  exit 1
fi
