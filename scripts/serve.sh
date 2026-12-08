#!/usr/bin/env bash
# 启动本地静态服务打开核验台：bash scripts/serve.sh [端口]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PORT="${1:-${PORT:-8000}}"
# 优先使用带显式 JS MIME 的 serve.py；若 Python 不可用则退回标准库 http.server。
if command -v python3 >/dev/null 2>&1; then
  exec python3 "$ROOT/scripts/serve.py" "$PORT" "$ROOT"
fi
echo "未找到 python3，改用 python -m http.server" >&2
exec python -m http.server "$PORT" --bind 127.0.0.1
