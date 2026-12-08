#!/usr/bin/env bash
# 真实浏览器核验：启动本地静态服务，用本机 Google Chrome 无头模式加载
# tests/browser-tests.html（共享套件 + index.html iframe 冒烟），
# 从导出的 DOM 中读取最终结果标记并以退出码表达成败。
# 仅访问 localhost，不联网、不安装任何东西。
set -euo pipefail

PORT="${PORT:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHROME_BIN="${CHROME_BIN:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
URL="http://localhost:${PORT}/tests/browser-tests.html"
DUMP="/tmp/draft-browser-tests-$$.html"
CHROME_LOG="/tmp/draft-browser-chrome-$$.log"
HTTP_LOG="/tmp/draft-preview-http-$$.log"
SHOT="/tmp/draft-preview-index.png"

if [[ ! -x "$CHROME_BIN" ]]; then
  echo "[browser-check] 未找到 Chrome：$CHROME_BIN（可用 CHROME_BIN=/path/to/chrome 覆盖）"
  exit 2
fi

python3 -m http.server "$PORT" --directory "$ROOT" >"$HTTP_LOG" 2>&1 &
SRV_PID=$!
cleanup() {
  kill "$SRV_PID" 2>/dev/null || true
  rm -f "$DUMP"
}
trap cleanup EXIT

# 等待静态服务就绪（最多 5 秒）。
for _ in $(seq 1 50); do
  if curl -sf -o /dev/null "http://localhost:${PORT}/index.html"; then
    break
  fi
  sleep 0.1
done

echo "[browser-check] 打开 $URL"
"$CHROME_BIN" \
  --headless=new \
  --disable-gpu \
  --no-first-run \
  --no-default-browser-check \
  --disable-extensions \
  --virtual-time-budget=25000 \
  --dump-dom "$URL" >"$DUMP" 2>"$CHROME_LOG" || {
    echo "[browser-check] Chrome 执行失败，日志：$CHROME_LOG"
    exit 3
  }

# 顺带导出首页截图，供人工/视觉核验（失败不影响测试结论）。
"$CHROME_BIN" \
  --headless=new \
  --disable-gpu \
  --no-first-run \
  --window-size=1440,2200 \
  --virtual-time-budget=5000 \
  --screenshot="$SHOT" \
  "http://localhost:${PORT}/index.html" >/dev/null 2>&1 || true
echo "[browser-check] 首页截图：$SHOT"

if grep -q 'BROWSER_TESTS_PASS' "$DUMP" && grep -q 'data-fail="0"' "$DUMP"; then
  echo "[browser-check] BROWSER_CHECK_PASS"
  grep -o 'data-pass="[0-9]*" data-fail="0"' "$DUMP" | head -1 || true
  exit 0
fi

echo "[browser-check] BROWSER_CHECK_FAIL —— 结果标记："
grep -o 'id="final-result"[^>]*>[^<]*' "$DUMP" | head -3 || true
echo "[browser-check] Chrome 日志尾部："
tail -n 20 "$CHROME_LOG" || true
exit 1
