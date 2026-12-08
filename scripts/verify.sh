#!/usr/bin/env bash
# 一键核验：Node 核心逻辑/颜色测试 + 本机 Chrome headless 真实浏览器测试
# （浏览器运行器会自行启动 127.0.0.1 静态服务、做资源冒烟、截图并写报告）。
# 仅使用本机已有运行时与合成输入，不联网、不安装依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "============================================================"
echo " [1/2] Node 逻辑与 RGBA 颜色解码测试"
echo "============================================================"
node tests/node/run-tests.mjs

echo
echo "============================================================"
echo " [2/2] Chrome headless 浏览器端真实 Canvas 颜色核验"
echo "============================================================"
node tests/e2e/run-browser-tests.mjs

echo
echo "============================================================"
echo " 全部核验通过。证据目录: tests/results/"
echo "   - node-report.json            Node 测试明细与场景数值"
echo "   - browser-report.json         浏览器测试明细"
echo "   - browser-run-summary.json    运行器汇总（含截图状态）"
echo "   - index-audit.json            产品入口页自审计报告"
echo "   - index.png / browser-tests.png  截图取证"
echo "============================================================"
echo "VERIFY_ALL_GREEN"
