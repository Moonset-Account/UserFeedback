#!/usr/bin/env bash
# verify.sh —— 本题一键核验：单元边界测试 + 真实 HTTP 集成测试 + 真实 Chrome E2E + 隐私扫描。
# 全程仅访问 127.0.0.1，不联网安装任何依赖（项目零第三方依赖）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p logs

echo "=============================================================="
echo " 飞书投影片分享 · 本地数据最小化核验"
echo " 工作目录: $ROOT"
echo " Node: $(node --version)  Python: $(python3 --version 2>/dev/null || echo 'n/a')"
echo "=============================================================="

echo
echo "[1/4] 纯逻辑单元 + 边界测试 (node:test)"
node --test tests/share-core.test.mjs

echo
echo "[2/4] 本地服务器真实 HTTP 集成测试（临时端口 + 真实 302 链）"
node --test tests/server-integration.test.mjs

echo
echo "[3/4] 真实 Chrome CDP 端到端测试（历史退回 + 两跳 + 回执）"
node tests/e2e-chrome.mjs

echo
echo "[4/4] 回执与日志私有标记扫描（在线回执需另开 npm run serve；本步至少递归扫描 logs/ 全部 JSONL）"
node scripts/check-privacy.mjs

echo
echo "=============================================================="
echo " 全部核验步骤执行完成。"
echo " 人工浏览器入口: npm run serve  ->  http://127.0.0.1:8123/"
echo "=============================================================="
