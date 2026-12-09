#!/usr/bin/env bash
# 真实浏览器核验入口（shell 薄封装）：实际逻辑在零依赖 Node 编排器中，
# 它会启动 127.0.0.1 静态服务、查找本机 Chrome/Chromium/Edge 并执行
# tests/browser.test.html，解析页面写出的断言结果。
#
# 用法：
#   bash scripts/run-browser-tests.sh
#   PORT=8132 CHROME_BIN=/path/to/Chrome bash scripts/run-browser-tests.sh
# 也可直接：node scripts/browser-check.mjs
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export PORT="${PORT:-8131}"
exec node "$ROOT/scripts/browser-check.mjs"
