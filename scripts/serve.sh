#!/usr/bin/env bash
# 启动本地静态服务（仅绑定 127.0.0.1，不联网、不安装依赖）。
# 用法： bash scripts/serve.sh [端口]   默认端口 8123
set -euo pipefail

PORT="${1:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "静态根目录: $ROOT"
echo "浏览器入口: http://127.0.0.1:${PORT}/index.html"
echo "测试页:     http://127.0.0.1:${PORT}/tests/tests.html"
echo "按 Ctrl+C 停止。"

cd "$ROOT"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
