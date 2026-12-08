#!/usr/bin/env bash
# 无头核验：启动本地静态服务，用本机 Chrome 的 headless 模式打开测试页，
# 等待 OfflineAudioContext 全部渲染完成后 dump DOM，检查 #summary 与 <title>。
# 仅访问 127.0.0.1，不访问任何外部地址。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8731}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
URL="http://127.0.0.1:${PORT}/tests/index.html"

cd "$ROOT"
python3 -m http.server "$PORT" --bind 127.0.0.1 >/tmp/feedback-http.log 2>&1 &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT

# 等服务就绪
READY=0
for _ in $(seq 1 50); do
  if curl -s -o /dev/null "http://127.0.0.1:${PORT}/tests/index.html"; then
    READY=1
    break
  fi
  sleep 0.1
done
if [ "$READY" -ne 1 ]; then
  echo "本地静态服务未在 127.0.0.1:${PORT} 就绪，见 /tmp/feedback-http.log"
  exit 2
fi

OUT="$(mktemp -t headless-dom.XXXXXX).html"
PROFILE="$(mktemp -d -t chrome-profile.XXXXXX)"
COMMON_FLAGS=(
  --disable-gpu
  --no-first-run
  --no-default-browser-check
  --disable-extensions
  --virtual-time-budget=20000
  --user-data-dir="$PROFILE"
  --dump-dom
)

# 新版 Chrome 用 --headless=new，旧版仅认识 --headless；
# 以输出中是否出现测试页标记判定渲染是否成功，而不是进程退出码。
"$CHROME" --headless=new "${COMMON_FLAGS[@]}" "$URL" > "$OUT" 2>/dev/null || true
if ! grep -q 'id="summary"' "$OUT"; then
  "$CHROME" --headless "${COMMON_FLAGS[@]}" "$URL" > "$OUT" 2>/dev/null || true
fi

echo "---- title ----"
grep -o '<title>[^<]*</title>' "$OUT" || true
echo "---- summary ----"
grep -o '<div id="summary"[^>]*>[^<]*</div>' "$OUT" || true
echo "---- 失败项（若有）----"
grep -c 'class="check bad"' "$OUT" || true

if grep -q 'ALL TESTS PASSED' "$OUT"; then
  echo "HEADLESS CHECK: PASS"
  exit 0
fi
if grep -q '运行中' "$OUT"; then
  echo "HEADLESS CHECK: FAIL（虚拟时间预算内测试未跑完，可调大 --virtual-time-budget）"
else
  echo "HEADLESS CHECK: FAIL（详见 $OUT）"
fi
exit 1
