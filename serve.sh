#!/usr/bin/env bash
# 校样台 · 本地静态服务入口（仅绑定 loopback，不联网、不安装依赖）
# 用法：bash serve.sh [端口]   （默认 8123，也可用 PORT=xxxx bash serve.sh）
set -euo pipefail

cd "$(dirname "$0")"

PORT="${1:-${PORT:-8123}}"

echo "校样台本地静态服务"
echo "  应用入口：   http://127.0.0.1:${PORT}/index.html"
echo "  浏览器核验： http://127.0.0.1:${PORT}/tests/browser-check.html"
echo "  按 Ctrl-C 停止。"
echo

exec python3 -m http.server "${PORT}" --bind 127.0.0.1
