#!/usr/bin/env bash
# 本地静态服务（仅绑定 127.0.0.1，不访问任何外部目标）
set -euo pipefail
PORT="${1:-8123}"
cd "$(dirname "$0")"
echo "ClipGuard 本地静态服务: http://127.0.0.1:${PORT}/"
echo "  演示页:    http://127.0.0.1:${PORT}/index.html"
echo "  浏览器测试: http://127.0.0.1:${PORT}/tests/browser-test.html"
exec python3 -m http.server "${PORT}" --bind 127.0.0.1
