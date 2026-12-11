#!/usr/bin/env bash
# 一键运行本题全部本地核验：Node 核心测试 + 真实 Chrome CDP 浏览器核验。
# 用法：bash scripts/verify.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT}"

echo "==> [1/2] Node 核心/逻辑测试（FakeCacheStorage 全编排）"
node --test tests/core.test.mjs

echo "==> [2/2] 真实浏览器核验（Chrome CDP：测试页 13 项断言 + 主入口 UI 退场场景）"
node --test tests/browser-cdp.test.mjs

echo "==> 全部核验完成。"
