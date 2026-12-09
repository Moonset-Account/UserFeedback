#!/usr/bin/env bash
# 启动本地静态服务器（仅绑定回环地址）。
# 用法：PORT=8123 bash scripts/serve.sh
set -euo pipefail
PORT="${PORT:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "静态服务根目录：$ROOT"
echo "浏览器入口：  http://127.0.0.1:${PORT}/index.html"
echo "自动核验页：  http://127.0.0.1:${PORT}/verify.html"
echo "按 Ctrl+C 停止。"
exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT"
