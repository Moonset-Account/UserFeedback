#!/usr/bin/env bash
# 以纯静态 HTTP 服务打开图版浏览器（不启动任何后端；前端自动回退到 data/**.json）。
# 用法：bash scripts/serve_static.sh [端口]   （默认 8000）
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-${PORT:-8000}}"
echo "静态服务: http://127.0.0.1:${PORT}/index.html"
exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$PWD"
