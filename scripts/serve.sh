#!/usr/bin/env bash
# 启动本地静态服务（默认 http://127.0.0.1:8123）。
# 用法: bash scripts/serve.sh [port]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${1:-${PORT:-8123}}"
cd "${WORKSPACE}"
echo "入口: http://127.0.0.1:${PORT}/index.html"
echo "自测: http://127.0.0.1:${PORT}/index.html?selftest=1"
exec node scripts/serve.mjs --port "${PORT}"
