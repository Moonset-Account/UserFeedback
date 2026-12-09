#!/usr/bin/env bash
# run-browser-tests.sh — 用本机 Chrome/Chromium 无头模式运行 tests/browser-tests.html
# 零依赖（不需要 Playwright/Puppeteer/联网安装）。会自动复用或启动 127.0.0.1 静态服务。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8123}"
URL="http://127.0.0.1:${PORT}/tests/browser-tests.html"
ENTRY="http://127.0.0.1:${PORT}/index.html"

# 选择浏览器可执行文件
CHROME_BIN="${CHROME_BIN:-}"
if [ -z "$CHROME_BIN" ]; then
  for candidate in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
    "/usr/bin/google-chrome" \
    "/usr/bin/chromium" \
    "/usr/bin/chromium-browser"; do
    if [ -x "$candidate" ]; then CHROME_BIN="$candidate"; break; fi
  done
fi
if [ -z "$CHROME_BIN" ] || [ ! -x "$CHROME_BIN" ]; then
  echo "未找到 Chrome/Chromium/Edge，可设置 CHROME_BIN=/path/to/browser 后重试。" >&2
  exit 2
fi
echo "使用浏览器：$CHROME_BIN"

# 复用已在运行的静态服务；否则自行启动一个
SERVER_PID=""
if curl -fsS --max-time 2 "$ENTRY" -o /dev/null 2>/dev/null; then
  echo "检测到端口 ${PORT} 已有静态服务，直接复用。"
else
  echo "启动本地静态服务（端口 ${PORT}）…"
  python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT" >"${TMPDIR:-/tmp}/feedback-studio-http.log" 2>&1 &
  SERVER_PID=$!
  trap 'if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null || true; fi' EXIT
  for _ in $(seq 1 50); do
    if curl -fsS --max-time 1 "$ENTRY" -o /dev/null 2>/dev/null; then break; fi
    sleep 0.2
  done
  curl -fsS --max-time 3 "$ENTRY" -o /dev/null || { echo "静态服务启动失败，见日志"; cat "${TMPDIR:-/tmp}/feedback-studio-http.log"; exit 1; }
fi

PROFILE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/feedback-studio-chrome-XXXXXX")"
# 注意：macOS BSD mktemp 要求 X 占位符位于模板末尾，因此转储/日志文件不加后缀。
DUMP_FILE="$(mktemp "${TMPDIR:-/tmp}/feedback-studio-dump-XXXXXX")"
ERR_FILE="$(mktemp "${TMPDIR:-/tmp}/feedback-studio-chrome-err-XXXXXX")"
trap 'rm -rf "$PROFILE_DIR" "$DUMP_FILE" "$ERR_FILE" 2>/dev/null || true; if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null || true; fi' EXIT

echo "无头浏览器执行测试页（virtual-time-budget=20000）…"
set +e
"$CHROME_BIN" \
  --headless \
  --no-sandbox \
  --disable-gpu \
  --disable-dev-shm-usage \
  --no-first-run \
  --no-default-browser-check \
  --disable-extensions \
  --user-data-dir="$PROFILE_DIR" \
  --virtual-time-budget=20000 \
  --dump-dom \
  "$URL" >"$DUMP_FILE" 2>"$ERR_FILE"
CHROME_RC=$?
set -e

# 提取 #output 文本与标题
python3 - "$DUMP_FILE" <<'PY'
import sys, re, html
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
m = re.search(r'<pre id="output"[^>]*>(.*?)</pre>', raw, re.S)
if m:
    print(html.unescape(re.sub(r"<[^>]+>", "", m.group(1))))
else:
    print("（未找到 #output，页面可能未执行）")
title = re.search(r"<title>(.*?)</title>", raw, re.S)
if title:
    print("页面标题：" + html.unescape(title.group(1)).strip())
PY

if grep -q "BROWSER_TESTS_PASS" "$DUMP_FILE"; then
  echo "BROWSER TESTS PASSED"
  exit 0
fi

echo "浏览器测试未通过（chrome rc=$CHROME_RC）。Chrome stderr 末尾：" >&2
tail -n 30 "$ERR_FILE" >&2 || true
echo "DOM 转储末尾摘录：" >&2
python3 - "$DUMP_FILE" <<'PY' >&2
import sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
print(raw[-3000:])
PY
exit 1
