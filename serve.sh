#!/usr/bin/env bash
# 仅绑定回环地址的本地静态服务；不联网、不访问外部目标。
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8123}"
echo "本地静态服务: http://127.0.0.1:${PORT}/index.html  (Ctrl-C 停止)"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
