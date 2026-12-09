#!/usr/bin/env bash
# 一键核验：Node 逻辑/HTTP 测试 + 真实 Chrome 的浏览器断言与 index.html E2E。
# 用法：bash scripts/verify.sh   （或 npm run verify）
# 仅使用本机 Node 与已安装的 Chrome；不联网、不安装依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> [1/2] Node 逻辑与本地静态服务测试（零依赖）"
node --test test/core.test.mjs test/server.test.mjs

echo "==> [2/2] 真实 Chrome（CDP）：browser-tests 36 项断言 + index.html 入口 E2E"
node --test test/browser-cdp.test.mjs test/index-smoke.test.mjs

echo ""
echo "============================================================"
echo "  全部核验通过：36 项 Node/HTTP/CLI 断言 + 36 项浏览器断言 + index 入口 E2E"
echo "  浏览器入口：npm start 后打开 http://127.0.0.1:8123/"
echo "============================================================"
