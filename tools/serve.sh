#!/usr/bin/env bash
# 启动索引尺的本地静态服务（仅绑定 127.0.0.1）。
# 用法：./tools/serve.sh [端口]   或   PORT=9000 ./tools/serve.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8123}}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请改用任意静态服务器，例如：npx --no-install http-server . -p ${PORT}" >&2
  exit 1
fi

echo "索引尺工作区：${ROOT}"
echo "静态服务地址：http://127.0.0.1:${PORT}/index.html"
echo "浏览器自测页：http://127.0.0.1:${PORT}/tests/browser.html"
echo "按 Ctrl+C 停止。"

exec python3 -m http.server "${PORT}" --bind 127.0.0.1 --directory "${ROOT}"
