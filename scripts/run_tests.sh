#!/usr/bin/env bash
# 本地静态服务 + headless Chrome 自动核验。
# 全程只绑定 127.0.0.1，不访问任何外部地址，不安装任何依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8765}"
BASE="http://127.0.0.1:${PORT}"
OUT_DIR="${ROOT}/tests/output"
mkdir -p "${OUT_DIR}"

CHROME="${CHROME_BIN:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
if [ ! -x "${CHROME}" ]; then
  echo "未找到 Chrome：${CHROME}（可用 CHROME_BIN 指定路径）" >&2
  exit 2
fi

# 1) 启动只绑定 localhost 的静态服务
cd "${ROOT}"
python3 -m http.server "${PORT}" --bind 127.0.0.1 >"${OUT_DIR}/server.log" 2>&1 &
SERVER_PID=$!
trap 'kill ${SERVER_PID} 2>/dev/null || true' EXIT

# 2) 轮询等待端口就绪（最多约 5 秒）
READY=0
for _ in $(seq 1 50); do
  if python3 -c "import urllib.request,sys; urllib.request.urlopen('${BASE}/index.html', timeout=1).read(16)" >/dev/null 2>&1; then
    READY=1; break
  fi
  python3 -c "import time; time.sleep(0.1)"
done
if [ "${READY}" -ne 1 ]; then
  echo "本地静态服务启动失败，见 ${OUT_DIR}/server.log" >&2
  exit 2
fi
echo "静态服务已就绪：${BASE}（PID ${SERVER_PID}）"

# 3) headless Chrome 跑测试页（虚拟时钟预算 10 秒，含 iframe 冒烟）
"${CHROME}" \
  --headless=new \
  --disable-gpu \
  --no-sandbox \
  --no-first-run \
  --disable-extensions \
  --disable-background-networking \
  --disable-sync \
  --virtual-time-budget=10000 \
  --dump-dom \
  "${BASE}/tests/test.html" >"${OUT_DIR}/test-dom.html" 2>"${OUT_DIR}/chrome-test.log"

# 4) 解析结果并按通过/失败决定退出码
python3 -I "${ROOT}/scripts/parse_results.py" "${OUT_DIR}/test-dom.html"

# 5) 截图留痕：入口页与 37 键压力页状态（通过 URL hash 触发重建由 app 不支持，改为默认样例页）
"${CHROME}" \
  --headless=new \
  --disable-gpu \
  --no-sandbox \
  --no-first-run \
  --disable-extensions \
  --window-size=1400,1200 \
  --screenshot="${OUT_DIR}/screenshot-index.png" \
  "${BASE}/index.html" >/dev/null 2>"${OUT_DIR}/chrome-shot.log" || true

echo
echo "产物目录：${OUT_DIR}"
echo "  - test-dom.html      测试页完整 DOM（含每条用例结果）"
echo "  - screenshot-index.png 入口页截图"
echo "  - server.log         静态服务日志"
