#!/bin/sh
# 一键核验（只跑本地）：内容 + 单元 + HTTP + 真实无头 Chrome 端到端 + 性能。
# 若本机没有 Chrome/Chromium，浏览器相关测试会自动跳过并说明原因。
set -e
cd "$(dirname "$0")/.."
echo "== 1/2 内容、单元与 HTTP 层 =="
node --test --test-timeout=20000 tests/content.test.mjs tests/core.test.mjs tests/http.test.mjs
echo "== 2/2 浏览器端到端与性能 =="
node --test --test-timeout=90000 tests/browser.test.mjs tests/ui-button.test.mjs tests/reorder.test.mjs tests/plain-static.test.mjs tests/perf.test.mjs
