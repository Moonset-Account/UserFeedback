#!/usr/bin/env bash
# 用 Python 标准库启动本地静态服务打开本工作台（无需安装任何依赖）。
# 用法：./serve.sh [端口]   默认端口 8123
set -euo pipefail

PORT="${1:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "静态服务根目录：$ROOT"
echo "浏览器入口：    http://localhost:${PORT}/"
echo "浏览器测试页：  http://localhost:${PORT}/tests/browser-tests.html"
echo "按 Ctrl+C 停止。"
exec python3 -m http.server "$PORT" --directory "$ROOT"
