#!/usr/bin/env bash
# 本地静态服务入口：python3 -m http.server（无需联网安装任何依赖）。
# 用法：bash serve.sh [端口]   （默认 8123，绑定 127.0.0.1）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

PORT="${1:-${VERIFY_PORT:-8123}}"
HOST="${HOST:-127.0.0.1}"

echo "================================================================"
echo " 分享组件预览台静态服务"
echo " 根目录 : $ROOT"
echo " 入口   : http://${HOST}:${PORT}/index.html"
echo " 浏览器自检 : http://${HOST}:${PORT}/tests/browser.html"
echo " 按 Ctrl+C 停止"
echo "================================================================"

exec python3 -m http.server "$PORT" --bind "$HOST"
