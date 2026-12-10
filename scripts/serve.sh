#!/usr/bin/env sh
# 启动本地静态 HTTP 服务（仅监听本机回环地址，不访问任何外部目标）。
# 用法：./scripts/serve.sh [端口]
set -eu

PORT="${1:-8080}"
DIR="$(cd "$(dirname "$0")/.." && pwd)"

echo "静态目录: $DIR"
echo "演示入口: http://127.0.0.1:${PORT}/index.html"
echo "浏览器测试: http://127.0.0.1:${PORT}/tests/browser/test.html"
echo "按 Ctrl+C 停止。"

cd "$DIR"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
