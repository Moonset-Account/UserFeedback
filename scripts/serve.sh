#!/usr/bin/env bash
# 仅绑定 localhost 的静态文件服务，不访问任何外部目标。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8000}"
echo "本地静态服务已启动（仅监听 127.0.0.1）："
echo "  编辑页：       http://127.0.0.1:${PORT}/index.html"
echo "  浏览器测试页： http://127.0.0.1:${PORT}/tests/browser-tests.html"
echo "按 Ctrl+C 停止。"
exec python3 -I -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT"
