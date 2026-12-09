#!/usr/bin/env bash
# 校样台 · 一键运行全部本地测试
#   1) Node 内置 test runner：纯次序逻辑（正常 + 4/7 边界 + 随机重复不变量）
#   2) 零依赖 CDP 核验器：启动静态服务与本机 headless Chrome，
#      跑浏览器全套用例，并在 CDP 层独立监听子文档帧导航。
# 用法：bash tests/run.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "${ROOT}"

echo "== [1/2] Node 纯逻辑测试 =="
node --test tests/order.test.js

echo
echo "== [2/2] 浏览器真实核验（headless Chrome + CDP） =="
if [[ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]] || command -v chromium >/dev/null 2>&1 || command -v google-chrome >/dev/null 2>&1; then
  node tests/cdp-run.cjs
else
  echo "未发现本机 Chrome/Chromium。"
  echo "可改用：bash serve.sh 后在浏览器打开 http://127.0.0.1:8123/tests/browser-check.html"
fi
