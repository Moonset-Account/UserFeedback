#!/usr/bin/env bash
# 本地核验脚本：仅运行零依赖 Node 测试并启动/提示 localhost 静态服务。
# 不联网、不安装任何包。用法：bash scripts/verify-local.sh
set -euo pipefail

cd "$(dirname "$0")/.."

echo "== 1/2 Node 核心测试（零依赖） =="
node tests/node/node-tests.mjs

echo
echo "== 2/2 本地静态服务 =="
PORT="${PORT:-8123}"
echo "如服务未启动，请在另一个终端执行："
echo "  python3 -m http.server ${PORT} --bind 127.0.0.1"
echo "然后打开："
echo "  http://127.0.0.1:${PORT}/index.html"
echo "  http://127.0.0.1:${PORT}/tests/browser/test.html"
