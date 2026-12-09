#!/usr/bin/env bash
# 启动本地静态服务（仅绑定 127.0.0.1，零依赖，不联网）。
# 用法：bash scripts/serve.sh [端口]   或   PORT=8123 bash scripts/serve.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8123}}"

echo "静态服务根目录：$ROOT"
echo "浏览器入口：     http://127.0.0.1:${PORT}/index.html"
echo "浏览器核验页：   http://127.0.0.1:${PORT}/tests/browser.test.html"
echo "按 Ctrl-C 停止。"

exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT"
