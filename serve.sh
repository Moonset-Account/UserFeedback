#!/usr/bin/env bash
# 以本地 HTTP 静态服务打开本题工作区（ES 模块与 fetch JSON 不能走 file://）。
# 用法：./serve.sh [端口]   （默认 8123，也可用 PORT=8000 ./serve.sh）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PORT="${1:-${PORT:-8123}}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请改用任意静态服务器，例如：npx --yes serve .（需联网，本任务默认不安装依赖）" >&2
  exit 1
fi

echo "密封批注本地核验台：http://127.0.0.1:${PORT}/"
echo "  入口 index.html | 内部审稿页 review.html | 公开页 public.html | 自检 tests.html"
echo "按 Ctrl+C 停止服务。"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
