#!/bin/sh
# 启动仅绑定 127.0.0.1 的本地静态服务，用于浏览器手动核验。
# 用法：./serve.sh [端口]
set -eu

PORT="${1:-8123}"
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

echo "静态服务根目录: $DIR"
echo "浏览器入口:     http://127.0.0.1:${PORT}/index.html"
echo "按 Ctrl+C 停止。"

cd "$DIR"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
