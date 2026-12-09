#!/usr/bin/env bash
# 用 Python 内置静态服务器打开浏览器入口（零依赖、仅监听本机）。
# 用法: bash scripts/serve.sh [端口]   （默认 8123）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8123}}"

echo "静态服务根目录: $ROOT_DIR"
echo "浏览器入口:     http://127.0.0.1:${PORT}/index.html"
echo "可选场次:       http://127.0.0.1:${PORT}/index.html?session=S-2026-02"
echo "慢脚本复现:     npm run serve:slow-scale （Node 测试服务器，刻度延迟 300ms）"
echo "按 Ctrl+C 停止。"

cd "$ROOT_DIR"
exec python3 -m http.server "$PORT" --bind 127.0.0.1
