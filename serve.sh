#!/usr/bin/env bash
# 仅绑定本地回环地址的静态服务，不联网、不监听外部网卡。
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8000}"
echo "本地静态服务已启动（仅 127.0.0.1）："
echo "  页面入口： http://127.0.0.1:${PORT}/index.html"
echo "  停止服务： Ctrl+C"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
