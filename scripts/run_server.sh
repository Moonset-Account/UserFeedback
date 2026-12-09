#!/usr/bin/env bash
# 启动图版浏览器的合成本地后端（同时提供静态入口与 /api/v1 汇合接口、请求台账）。
# 用法：bash scripts/run_server.sh [端口]   （默认 8123，仅监听 127.0.0.1）
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-${PORT:-8123}}"
exec python3 server/mock_server.py --host 127.0.0.1 --port "$PORT"
