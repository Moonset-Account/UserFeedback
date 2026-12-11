#!/usr/bin/env bash
# 运行全部 Node 侧真实测试：
#   1) node:test 原生 runner（同一套用例定义）
#   2) 共享迷你套件 runner（--expose-gc 启用 WeakRef 回收断言）
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== [1/2] node --test tests/node.test.js =="
node --expose-gc --test tests/node.test.js

echo
echo "== [2/2] 共享套件 runner（含 WeakRef + gc 回收断言） =="
node --expose-gc tests/run-suites.mjs
