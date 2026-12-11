#!/usr/bin/env bash
# 备用静态服务入口：使用 Python 3 标准库（无需安装任何依赖）。
# 用法：bash scripts/serve.sh        # 默认 127.0.0.1:8123
#       PORT=8200 bash scripts/serve.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${PORT:-8123}"
HOST="${HOST:-127.0.0.1}"

echo "Serving ${ROOT_DIR}"
echo "入口: http://${HOST}:${PORT}/"
exec python3 -I -m http.server "${PORT}" --bind "${HOST}" --directory "${ROOT_DIR}"
