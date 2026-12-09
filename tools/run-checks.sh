#!/usr/bin/env bash
# tools/run-checks.sh —— 本地全量核验入口（无需联网、无需安装依赖）。
# 步骤：
#   1) 用 Python 标准库确定性生成全部合成 PNG 样例与 manifest（含精确 927B 主样本）；
#   2) 运行 Node 真实测试（结构 / 927 契约 / 边界 / 篡改防御 / 性能）；
#   3) 运行端到端契约报告（独立解码器 RGBA 比对 + 尺寸账 + 泄漏扫描）；
#   4) 启动 127.0.0.1 静态服务，用本机 Chrome headless 跑浏览器 Canvas 核验。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${PORT:-8123}"
SERVER_LOG="${TMPDIR:-/tmp}/png-credit-http-${PORT}.log"
SERVER_PID=""

cleanup() {
  if [[ -n "${SERVER_PID}" ]] && kill -0 "${SERVER_PID}" 2>/dev/null; then
    kill "${SERVER_PID}" 2>/dev/null || true
    wait "${SERVER_PID}" 2>/dev/null || true
  fi
  rm -f "${SERVER_LOG}"
}
trap cleanup EXIT INT TERM

echo "================================================================"
echo " 1/4 生成合成样例（tools/generate-samples.py）"
echo "================================================================"
python3 tools/generate-samples.py

echo
echo "================================================================"
echo " 2/4 Node 测试（tests/core.test.mjs）"
echo "================================================================"
node --test tests/core.test.mjs

echo
echo "================================================================"
echo " 3/4 端到端契约核验（tools/verify-contract.mjs）"
echo "================================================================"
node tools/verify-contract.mjs

echo
echo "================================================================"
echo " 4/4 本地静态服务 + headless Chrome 浏览器核验"
echo "================================================================"
python3 -m http.server "${PORT}" --bind 127.0.0.1 >"${SERVER_LOG}" 2>&1 &
SERVER_PID=$!

# 等待静态服务就绪（最多 ~10s）
ready=0
for ((i = 0; i < 100; i += 1)); do
  if curl -fsS "http://127.0.0.1:${PORT}/index.html" -o /dev/null 2>/dev/null; then
    ready=1
    break
  fi
  sleep 0.1
done
if [[ "${ready}" -ne 1 ]]; then
  echo "✗ 静态服务未能在 127.0.0.1:${PORT} 就绪，日志：" >&2
  cat "${SERVER_LOG}" >&2 || true
  exit 1
fi
curl -fsS "http://127.0.0.1:${PORT}/samples/manifest.json" -o /dev/null
echo "静态服务已就绪：http://127.0.0.1:${PORT}/"

node tools/run-browser-tests.mjs "http://127.0.0.1:${PORT}/tests/browser-tests.html"

echo
echo "---- 主页 index.html 自动载入主样本的冒烟核验 ----"
node tools/run-browser-tests.mjs "http://127.0.0.1:${PORT}/index.html"

echo
echo "================================================================"
echo " ✓ 全部核验完成：生成器 / Node 测试 / 契约报告 / 浏览器 Canvas / 主页冒烟"
echo " 浏览器手动入口：http://127.0.0.1:${PORT}/"
echo "================================================================"
