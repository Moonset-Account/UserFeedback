#!/usr/bin/env bash
# 启动本地静态 HTTP 服务打开浏览器入口。
# 用法: bash scripts/serve.sh [端口]   或  PORT=9000 bash scripts/serve.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8080}}"
BIND="127.0.0.1"

cd "$ROOT"

echo "=========================================================="
echo " IME 候选列表轮换回放 · 本地静态服务（仅 localhost）"
echo " 主入口（正确实现）: http://${BIND}:${PORT}/index.html"
echo " 缺陷复现对照页    : http://${BIND}:${PORT}/buggy.html"
echo " 浏览器测试页      : http://${BIND}:${PORT}/tests/browser/run.html"
echo " 按 Ctrl+C 停止服务"
echo "=========================================================="

exec python3 -m http.server "$PORT" --bind "$BIND"
