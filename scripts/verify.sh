#!/usr/bin/env bash
# 一键核验：Node 核心/边界/性能测试 + 真实 Chrome 浏览器核验（含静态服务冒烟）。
# 用法：bash scripts/verify.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "=========================================================="
echo "[1/2] Node 核心逻辑测试（正常 + 边界 + 防御 + 性能）"
echo "=========================================================="
node --test tests/core.test.mjs

echo ""
echo "=========================================================="
echo "[2/2] 真实浏览器核验（Chrome 无头 + 本地 HTTP 静态服务）"
echo "=========================================================="
PORT="${BROWSER_PORT:-8131}" bash "$ROOT/scripts/run-browser-tests.sh"

echo ""
echo "=========================================================="
echo "全部核验通过：Node 测试 + 浏览器真实排版/下载/最小化断言。"
echo "人工入口：bash scripts/serve.sh 然后打开 http://127.0.0.1:8123/index.html"
echo "=========================================================="
