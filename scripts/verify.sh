#!/usr/bin/env bash
# 一键核验：Node 确定性核心测试 + 本机无头 Chrome 真实栈测试。
# 用法：bash scripts/verify.sh
# 仅使用 localhost 与本机已安装的 Chrome；不联网、不安装依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "############################################################"
echo "# 步骤 1/2：Node 确定性测试（竞态顺序 / 内存账本 / 边界 / 基线判别）"
echo "############################################################"
node tests/node-tests.mjs

echo ""
echo "############################################################"
echo "# 步骤 2/2：无头 Chrome 浏览器测试（真实 PNG / ImageBitmap / Canvas）"
echo "############################################################"
bash scripts/run-browser-tests.sh

echo ""
echo "============================================================"
echo " 全部核验完成。人工入口：bash scripts/serve.sh"
echo " 然后浏览器打开 http://127.0.0.1:8123/index.html"
echo "============================================================"
