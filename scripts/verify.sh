#!/usr/bin/env bash
# 一键核验：先跑无浏览器逻辑测试，再跑 Chrome + CDP 真实浏览器与布局预算。
# 用法： bash scripts/verify.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "########## 1/2 核心规则逻辑核验（Node vm 执行真实 engine.js） ##########"
node scripts/run-logic-tests.mjs

echo
echo "########## 2/2 真实浏览器测试 + CDP LayoutCount 预算（≤8） ##########"
node scripts/run-browser-tests.mjs
