#!/usr/bin/env bash
# 仅用 Python 标准库在本机起静态服务，不联网、不安装任何依赖。
# 用法: ./serve.sh [端口]   (默认 8123，绑定 127.0.0.1)
set -euo pipefail

PORT="${1:-8123}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请先安装 Python 3，或改用任意静态服务器（例如: npx serve .）。" >&2
  exit 1
fi

echo "静态服务根目录: $ROOT"
echo "浏览器入口:      http://127.0.0.1:${PORT}/index.html"
echo "测试页面:        http://127.0.0.1:${PORT}/tests.html"
echo "按 Ctrl+C 停止。"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "$ROOT"
