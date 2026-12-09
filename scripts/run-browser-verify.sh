#!/usr/bin/env bash
# 真实浏览器核验入口（零第三方依赖）：
# 由 scripts/browser-verify.mjs 自动启动 127.0.0.1 静态服务、拉起本机
# Chrome/Chromium（headless + CDP），运行 verify.html 的题面场景并输出结论。
#
# 用法：
#   bash scripts/run-browser-verify.sh
#   CHROME_BIN=/path/to/Chrome bash scripts/run-browser-verify.sh
#
# 也可以先启动静态服务再手动在浏览器打开：
#   bash scripts/serve.sh
#   open http://127.0.0.1:8123/verify.html
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
exec node scripts/browser-verify.mjs
