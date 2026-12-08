#!/usr/bin/env bash
# 一键核验：Node 同套用例 → 本地静态服务可达性 → 无头 Chrome 打开入口与测试页。
# 仅使用本机工具与 localhost，不联网、不安装任何依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PORT="${PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

echo "=========================================================="
echo " 离线素材卡核验台 · 一键核验"
echo " 工作目录: $ROOT"
echo "=========================================================="

echo ""
echo "[1/4] Node 测试套件（tests/cases.js，与浏览器测试页同一份）"
node tests/run-node.mjs

echo ""
echo "[2/4] 启动本地静态服务 ${BASE} ..."
python3 "${ROOT}/scripts/serve.py" "${PORT}" "${ROOT}" >"${ROOT}/.verify-server.log" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "${SERVER_PID}" 2>/dev/null || true
  wait "${SERVER_PID}" 2>/dev/null || true
}
trap cleanup EXIT

for i in $(seq 1 30); do
  if curl -fsS "${BASE}/index.html" -o /dev/null 2>/dev/null; then break; fi
  sleep 0.2
done

echo "  - GET /index.html        -> $(curl -s -o /dev/null -w '%{http_code}' "${BASE}/index.html")"
echo "  - GET /tests.html        -> $(curl -s -o /dev/null -w '%{http_code}' "${BASE}/tests.html")"
echo "  - GET /src/core.js       -> $(curl -s -o /dev/null -w '%{http_code}' "${BASE}/src/core.js")"
echo "  - GET /src/app.js        -> $(curl -s -o /dev/null -w '%{http_code}' "${BASE}/src/app.js")"
echo "  - GET /tests/cases.js    -> $(curl -s -o /dev/null -w '%{http_code}' "${BASE}/tests/cases.js")"

echo ""
echo "[3/4] 无头 Chrome 浏览器冒烟（入口页内置自检 + 测试页用例执行）"
if [[ -x "${CHROME}" ]]; then
  TMP_DIR="${TMPDIR:-/tmp}"
  TMP_DOM_A="$(mktemp "${TMP_DIR}/material-index.XXXXXX")"
  TMP_DOM_T="$(mktemp "${TMP_DIR}/material-tests.XXXXXX")"
  "${CHROME}" --headless --no-sandbox --disable-gpu --no-first-run --disable-extensions \
    --virtual-time-budget=6000 --dump-dom "${BASE}/index.html" >"${TMP_DOM_A}" 2>/dev/null || true
  "${CHROME}" --headless --no-sandbox --disable-gpu --no-first-run --disable-extensions \
    --virtual-time-budget=6000 --dump-dom "${BASE}/tests.html" >"${TMP_DOM_T}" 2>/dev/null || true

  if grep -q "内置自检通过" "${TMP_DOM_A}"; then
    echo "  ✓ 入口页内置自检徽标显示「内置自检通过」"
  else
    echo "  ✗ 入口页未检测到「内置自检通过」，请查看转储: ${TMP_DOM_A}"
    grep -o 'self-check-badge[^>]*>[^<]*' "${TMP_DOM_A}" | head -3 || true
    exit 1
  fi

  if grep -q "全部通过：" "${TMP_DOM_T}"; then
    SUMMARY_LINE="$(grep -o '全部通过：[^<]*' "${TMP_DOM_T}" | head -1)"
    echo "  ✓ 浏览器测试页: ${SUMMARY_LINE}"
  else
    echo "  ✗ 浏览器测试页未出现「全部通过」，转储: ${TMP_DOM_T}"
    grep -o 'test-summary[^>]*>[^<]*' "${TMP_DOM_T}" | head -3 || true
    exit 1
  fi
  rm -f "${TMP_DOM_A}" "${TMP_DOM_T}"
else
  echo "  - 未找到 Chrome（${CHROME}），跳过无头浏览器冒烟；可手动打开 ${BASE}/tests.html"
fi

echo ""
echo "[4/4] 核验完成。人工入口："
echo "  核验台   : ${BASE}/index.html （或 ${BASE}/）"
echo "  浏览器测试: ${BASE}/tests.html"
echo "  常用端口  : PORT=8000 bash scripts/verify.sh"
echo "=========================================================="
