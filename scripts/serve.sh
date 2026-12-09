#!/usr/bin/env bash
# 以本地静态服务打开校样页入口（仅绑定 127.0.0.1，不联网、不安装）。
# 用法: bash scripts/serve.sh [端口]   默认端口 8123
set -euo pipefail

PORT="${1:-${PORT:-8123}}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v python3 >/dev/null 2>&1; then
  echo "静态根目录: $ROOT/web"
  echo "浏览器入口: http://127.0.0.1:${PORT}/index.html"
  echo "按 Ctrl-C 停止。"
  exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "$ROOT/web"
elif command -v node >/dev/null 2>&1; then
  echo "未找到 python3，改用 Node 内置静态服务器: http://127.0.0.1:${PORT}/index.html"
  exec node "$ROOT/scripts/static-server.cjs" "$PORT"
else
  echo "需要 python3 或 node 来启动静态服务。" >&2
  exit 1
fi
