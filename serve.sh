#!/usr/bin/env bash
# 启动纯本地静态服务（仅绑定回环地址，不联网）。
# 用法：./serve.sh 然后浏览器打开 http://127.0.0.1:8000/
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8000}"
echo "Serving on http://127.0.0.1:${PORT}/  (Ctrl+C 停止)"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
