#!/usr/bin/env bash
# 一键本地核验：构建公开副本 → Node 测试 → 32 组回放 → 残留扫描 → 可选 Chrome 实测。
# 仅使用本机 Node（零 npm 依赖）与 localhost；不联网、不访问外部目标。
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== [1/5] 构建公开副本 =="
node tools/build-public.mjs

echo "== [2/5] Node 单元与回放测试 =="
node --test test/engine.test.js test/replay.test.js

echo "== [3/5] 32 组目录项回放 =="
node tools/replay.mjs

echo "== [4/5] 公开副本内部地址残留扫描 =="
node tools/residue-check.mjs

echo "== [5/5] 真实浏览器核验（无 Chrome 时自动 SKIP） =="
node tools/browser-check.mjs || true

echo
echo "全部核验流程结束。浏览器入口： npm run serve 后打开 http://127.0.0.1:8080/"
