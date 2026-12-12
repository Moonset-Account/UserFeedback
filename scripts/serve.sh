#!/usr/bin/env bash
# 启动本题的本地静态入口（仅 localhost）。
# 用法：bash scripts/serve.sh [端口]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${1:-${PORT:-8123}}"

cd "${WORKSPACE_DIR}"

if command -v node >/dev/null 2>&1; then
  echo "使用 Node 零依赖静态服务器，端口 ${PORT}"
  exec node scripts/serve.mjs "${PORT}" 127.0.0.1
fi

echo "未找到 node，回退到 python3 http.server，端口 ${PORT}"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "${WORKSPACE_DIR}"
