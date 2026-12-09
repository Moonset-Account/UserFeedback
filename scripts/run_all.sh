#!/bin/zsh
# 一键运行全部本地核验（纯 localhost，不联网、不安装任何依赖）。
# 用法：./scripts/run_all.sh
set -euo pipefail

cd "$(dirname "$0")/.."

echo "=== 1/3 语法检查 ==="
python3 -m py_compile server.py tests/cdp_client.py tests/test_protocol.py tests/test_browser.py
echo "语法检查通过"

echo
echo "=== 2/3 协议级测试（原始 socket，正常 + 边界条件） ==="
python3 tests/test_protocol.py

echo
echo "=== 3/3 真实浏览器测试（headless Chrome，真实首绘/原位替换/零错过） ==="
python3 tests/test_browser.py

echo
echo "全部核验完成。浏览器截图与重复打开指标见 artifacts/ 目录。"
