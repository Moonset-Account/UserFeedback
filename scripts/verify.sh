#!/usr/bin/env bash
# 一键核验：运行零依赖 CDP 真实浏览器测试（自动寻找本机 Chrome/Chromium）。
# 可选环境变量:
#   CHROME_BIN=/path/to/Chrome   指定浏览器可执行文件
#   KEEP_SERVER=1                （预留）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "[verify] Node: $(node --version 2>/dev/null || echo 'missing')"
if [[ -n "${CHROME_BIN:-}" ]]; then
  echo "[verify] CHROME_BIN=$CHROME_BIN"
fi

node tests/browser-check.mjs "$@"
