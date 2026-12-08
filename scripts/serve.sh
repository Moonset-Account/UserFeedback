#!/usr/bin/env bash
# 启动本地静态 HTTP 服务打开浏览器入口（仅绑定 127.0.0.1，纯本地）。
# 用法：bash scripts/serve.sh [端口]   （默认 8000，也可用 PORT=xxxx）
# 使用仓库自带的 static-server.py（显式正确的 JS 模块 MIME）；
# 也可以改用标准命令：python3 -m http.server 8000 --bind 127.0.0.1
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-${1:-8000}}"

echo "============================================================"
echo " 产品说明图 · 八纹理预览活动解码核验台"
echo " 静态根目录: $ROOT"
echo " 浏览器入口: http://127.0.0.1:${PORT}/index.html"
echo " 浏览器测试: http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo " 按 Ctrl+C 停止服务"
echo "============================================================"

cd "$ROOT"
exec python3 scripts/static-server.py "$PORT"
