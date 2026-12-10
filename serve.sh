#!/usr/bin/env bash
# 一键启动本地静态服务（仅绑定 127.0.0.1）。
# 用法：./serve.sh [端口]   （默认 8123，也可用 PORT=xxxx ./serve.sh）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PORT="${1:-${PORT:-8123}}"

echo "双轨剪辑页 · 本地静态服务"
echo "工作目录: $SCRIPT_DIR"

if command -v python3 >/dev/null 2>&1; then
  echo "使用 python3 http.server，端口 $PORT（Ctrl+C 停止）"
  exec python3 -m http.server "$PORT" --bind 127.0.0.1
elif command -v node >/dev/null 2>&1; then
  echo "未找到 python3，改用零依赖 Node 静态服务器，端口 $PORT"
  exec node scripts/serve.mjs --port="$PORT" --host=127.0.0.1
else
  echo "错误：需要 python3 或 node 来启动静态服务。" >&2
  exit 1
fi
