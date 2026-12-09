#!/usr/bin/env bash
# 仅在本机回环地址提供静态服务；不联网、不安装依赖。
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8123}"
echo "标尺制作台静态服务：http://127.0.0.1:${PORT}/index.html"
echo "浏览器自测页：      http://127.0.0.1:${PORT}/tests.html"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
