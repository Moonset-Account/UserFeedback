#!/usr/bin/env bash
# 启动本地静态服务打开浏览器入口（仅绑定 loopback，不访问外网）。
# 用法：bash scripts/serve.sh [端口]   （默认 8123，可用 PORT 环境变量覆盖）
# 优先使用仓库自带的零依赖 Node 服务（正确发送 .mjs 的 JavaScript MIME）；
# 若本机没有 node，则回退到 python3 -m http.server。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${PORT:-${1:-8123}}"

cd "${ROOT_DIR}"

if command -v node >/dev/null 2>&1; then
  echo "[serve.sh] 使用 Node 静态服务 scripts/serve.mjs"
  exec node "${SCRIPT_DIR}/serve.mjs" "${PORT}"
fi

if command -v python3 >/dev/null 2>&1; then
  echo "[serve.sh] 未发现 node，回退 python3 -m http.server"
  echo "=============================================================="
  echo " fsync 校屏汇合演练 · 本地静态服务"
  echo " 入口（主页面双屏演练）: http://127.0.0.1:${PORT}/index.html"
  echo " 浏览器测试套件        : http://127.0.0.1:${PORT}/tests/browser.html"
  echo " 真实第二副页窗口      : http://127.0.0.1:${PORT}/secondary.html"
  echo " 提示：若浏览器控制台报 .mjs MIME 错误，请改用 Node 运行 scripts/serve.mjs"
  echo " 按 Ctrl+C 停止服务"
  echo "=============================================================="
  exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "${ROOT_DIR}"
fi

echo "未找到 node 或 python3，无法启动静态服务。" >&2
exit 1
