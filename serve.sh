#!/usr/bin/env bash
# 本地静态服务启动脚本（仅绑定 127.0.0.1，不联网）。
# 用法：./serve.sh [端口]   默认端口 8123
set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-${PORT:-8123}}"
echo "------------------------------------------------------------"
echo " 多语言节选导出核验台（纯本地合成样例）"
echo " 入口：   http://127.0.0.1:${PORT}/index.html"
echo " 测试页： http://127.0.0.1:${PORT}/tests.html"
echo " Node测试： node tests/node/run.js（另开终端）"
echo " 按 Ctrl-C 停止服务"
echo "------------------------------------------------------------"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
