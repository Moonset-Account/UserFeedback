#!/usr/bin/env bash
# scripts/serve.sh —— 用 Python 3 标准库启动仅绑定 127.0.0.1 的静态服务。
# 用法：./scripts/serve.sh [端口]   （默认 8123）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${1:-8123}"

echo "[serve.sh] 根目录：${ROOT_DIR}"
echo "[serve.sh] 浏览器入口：http://127.0.0.1:${PORT}/"
echo "[serve.sh] 完整浏览器测试页：http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo "[serve.sh] Ctrl+C 停止"

exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "${ROOT_DIR}"
