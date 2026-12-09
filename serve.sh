#!/usr/bin/env bash
# serve.sh — 在本机以静态 HTTP 服务打开本题浏览器入口（仅绑定 127.0.0.1）
# 用法：bash serve.sh [端口]   （默认 8123，也可用环境变量 PORT=xxxx）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${1:-${PORT:-8123}}"

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "非法端口：$PORT" >&2
  exit 2
fi

cd "$ROOT"
echo "=========================================================="
echo " 飞书防御性导出 · 本地静态服务"
echo " 入口：http://127.0.0.1:${PORT}/index.html"
echo " 浏览器测试页：http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo " 生成的公开导出：http://127.0.0.1:${PORT}/dist/public-print.html"
echo " 按 Ctrl+C 停止服务"
echo "=========================================================="
exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT"
