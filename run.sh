#!/bin/sh
# 启动本地静态 + API 服务（仅绑定 127.0.0.1，不联网、不安装依赖）
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8123}"
echo "打开浏览器访问: http://127.0.0.1:${PORT}/"
echo "浏览器自测页:     http://127.0.0.1:${PORT}/tests/browser-tests.html"
exec python3 -I server.py
