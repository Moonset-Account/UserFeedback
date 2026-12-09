#!/usr/bin/env bash
# 一键核验：1) 校验精确字节夹具可重建  2) 运行零依赖 Node 测试（内含真实 localhost HTTP）
# 浏览器入口需另行启动静态服务：npm run serve  -> http://127.0.0.1:8123/index.html
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> [1/2] 校验语言包精确字节夹具"
node tools/build-packages.mjs --check

echo
echo "==> [2/2] 运行 node:test 正常/边界/HTTP 服务/真实浏览器测试"
node --test test/fixtures.test.mjs test/runtime.test.mjs test/serve-script.test.mjs test/browser-smoke.test.mjs

echo
echo "全部核验通过。浏览器入口：npm run serve 后打开 http://127.0.0.1:8123/index.html"
