#!/usr/bin/env bash
# 用 Python 内置静态服务器在 localhost 打开本项目。
# 用法：bash scripts/serve.sh [端口]   （默认 8123）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8123}}"

cd "$ROOT"
echo "============================================================"
echo " 异步帧阅读器实验台"
echo " 静态根目录 : $ROOT"
echo " 浏览器入口 : http://127.0.0.1:${PORT}/index.html"
echo " 测试页面   : http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo " 按 Ctrl+C 停止服务"
echo "============================================================"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
