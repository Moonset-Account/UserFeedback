#!/usr/bin/env bash
# 本地静态服务：仅监听 localhost，不联网、不访问外部目标
# 用法：./serve.sh  [端口，默认 8123]
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8123}"
echo "静态服务已启动："
echo "  手动双窗口入口： http://localhost:${PORT}/index.html?win=win-A&run=RUN-001"
echo "                  http://localhost:${PORT}/index.html?win=win-B&run=RUN-001"
echo "  自动化核验台：   http://localhost:${PORT}/test.html"
echo "按 Ctrl-C 停止。"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
