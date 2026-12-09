#!/usr/bin/env bash
# 一键核验：Node 逻辑/边界测试 + 无头浏览器真实 DOM/Canvas 核验。
# 仅使用本机 Node 与已安装的 Chrome/Chromium/Edge；不联网。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${WORKSPACE}"

echo "== [1/2] Node 核心逻辑测试 =="
node --test tests/core.test.mjs

echo "== [2/2] 无头浏览器核验（CDP 执行 index.html?selftest=1） =="
node tests/run-headless.mjs
