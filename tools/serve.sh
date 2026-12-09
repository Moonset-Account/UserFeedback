#!/usr/bin/env bash
# 启动本地静态 HTTP 服务（仅绑定 127.0.0.1），用于打开浏览器入口与浏览器测试页。
# 用法：bash tools/serve.sh [端口]   （默认 8123）
set -euo pipefail

PORT="${1:-${PORT:-8123}}"
cd "$(dirname "$0")/.."

echo "静态服务根目录：$(pwd)"
echo "浏览器入口：      http://127.0.0.1:${PORT}/"
echo "浏览器测试页：    http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo "按 Ctrl-C 停止。"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
