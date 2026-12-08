#!/usr/bin/env bash
# 一键核验：Node 核心测试（mock Canvas 光栅 + 调用计数）+ 无头 Chrome 真实 Canvas 验收。
# 仅使用 localhost 与本机已安装浏览器；不联网、不安装依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "############################################################"
echo "# [1/2] Node 核心验收：node tests/core.test.mjs"
echo "############################################################"
node tests/core.test.mjs

echo
echo "############################################################"
echo "# [2/2] 浏览器真实 Canvas 验收：node scripts/run-browser-tests.mjs"
echo "############################################################"
node scripts/run-browser-tests.mjs

echo
echo "全部核验通过。也可运行 bash scripts/serve.sh 后用浏览器打开"
echo "  http://127.0.0.1:8123/index.html"
echo "  http://127.0.0.1:8123/tests/browser-tests.html"
