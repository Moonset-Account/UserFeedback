#!/usr/bin/env bash
# 启动本地静态服务，并用本机无头 Chrome（经 scripts/headless_check.py）运行：
#   1) tests/browser-tests.html —— 12 项核心确定性测试 + 5 项真实栈集成测试
#   2) index.html?selftest=a32 —— 浏览器入口的场景 A 端到端自检
#   3) index.html?selftest=b45 —— 浏览器入口的场景 B 端到端自检
#
# 用法：bash scripts/run-browser-tests.sh
# 可选环境变量：PORT（默认 8123）、CHROME_BIN、CHROME_NO_SANDBOX=1
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8123}"
cd "$ROOT"

CHROME_BIN="${CHROME_BIN:-}"
if [ -z "$CHROME_BIN" ]; then
  for candidate in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
    "/usr/bin/google-chrome" "/usr/bin/google-chrome-stable" \
    "/usr/bin/chromium" "/usr/bin/chromium-browser"; do
    if [ -x "$candidate" ]; then CHROME_BIN="$candidate"; break; fi
  done
fi
if [ -z "$CHROME_BIN" ]; then
  echo "[ERROR] 未找到 Chrome/Chromium/Edge；请设置 CHROME_BIN 后重试。" >&2
  exit 2
fi
export CHROME_BIN
echo "[info] 使用浏览器：$CHROME_BIN"

HTTP_LOG="$(mktemp -t frame-lab-http.XXXXXX.log)"
python3 -m http.server "$PORT" --bind 127.0.0.1 >"$HTTP_LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  rm -f "$HTTP_LOG" || true
}
trap cleanup EXIT

# 等待静态服务就绪。
ready=0
for _ in $(seq 1 50); do
  if python3 -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:${PORT}/index.html', timeout=1)" 2>/dev/null; then
    ready=1; break
  fi
  sleep 0.2
done
if [ "$ready" -ne 1 ]; then
  echo "[ERROR] 静态服务未就绪，日志：" >&2
  cat "$HTTP_LOG" >&2 || true
  exit 2
fi

failures=0

echo ""
echo "===== [1/3] 浏览器自动化测试页（核心套件 + 真实 ImageBitmap 集成） ====="
if ! python3 scripts/headless_check.py \
      "http://127.0.0.1:${PORT}/tests/browser-tests.html" \
      "__LAB_TEST_RESULTS__" 120; then
  failures=$((failures + 1))
fi

echo ""
echo "===== [2/3] 浏览器入口端到端自检：场景 A（32 帧） ====="
if ! python3 scripts/headless_check.py \
      "http://127.0.0.1:${PORT}/index.html?selftest=a32" \
      "__APP_SELFTEST__" 90; then
  failures=$((failures + 1))
fi

echo ""
echo "===== [3/3] 浏览器入口端到端自检：场景 B（45 帧逆序） ====="
if ! python3 scripts/headless_check.py \
      "http://127.0.0.1:${PORT}/index.html?selftest=b45" \
      "__APP_SELFTEST__" 90; then
  failures=$((failures + 1))
fi

echo ""
if [ "$failures" -eq 0 ]; then
  echo "[ALL BROWSER CHECKS PASSED]"
  exit 0
fi
echo "[BROWSER CHECKS FAILED] 失败组数：$failures" >&2
exit 1
