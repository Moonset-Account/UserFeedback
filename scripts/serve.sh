#!/usr/bin/env bash
# 启动本地静态服务（仅绑定 127.0.0.1，不访问外网）。
# 用法： bash scripts/serve.sh [端口]   默认 8000
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8000}}"
echo "[serve] root = $ROOT"
echo "[serve] 入口:   http://127.0.0.1:${PORT}/index.html"
echo "[serve] 测试页: http://127.0.0.1:${PORT}/tests/browser.html"
echo "[serve] 按 Ctrl-C 停止"
cd "$ROOT"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
