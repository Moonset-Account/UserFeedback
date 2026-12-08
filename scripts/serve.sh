#!/usr/bin/env bash
# 启动本地静态 HTTP 服务（仅绑定 loopback，无依赖、不联网）。
# 用法： bash scripts/serve.sh [端口]   （默认 8123，可用 PORT=xxxx 覆盖）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PORT="${1:-${PORT:-8123}}"
BIND="${BIND:-127.0.0.1}"

cd "$ROOT"
echo "================================================================"
echo " 波形视图静态服务已启动"
echo " 根目录 : $ROOT"
echo " 入口   : http://${BIND}:${PORT}/index.html"
echo " 测试页 : http://${BIND}:${PORT}/tests/browser-tests.html"
echo " 停止   : Ctrl+C"
echo "================================================================"
exec python3 -m http.server "$PORT" --bind "$BIND"
