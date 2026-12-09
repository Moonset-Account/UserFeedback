#!/usr/bin/env bash
# 一键本地核验：Node 纯逻辑测试 -> 生成合成样例 -> Python 独立核验
# -> （可选）本地浏览器无头测试。全程不联网、不安装依赖。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "== 1/4 Node 纯逻辑测试与样例独立核验（node --test，共 20 项） =="
node --test \
  "$ROOT/tests/serialization.test.mjs" \
  "$ROOT/tests/verify-sample.test.mjs"

echo "== 2/4 生成随题合成样例（样例文件已随仓库提供，此步可重复生成） =="
node "$ROOT/tests/generate-sample.mjs"

echo "== 3/4 Python 独立核验（python3 -I，仅标准库，第二套解析实现） =="
python3 -I "$ROOT/tests/verify_fragment.py" \
  "$ROOT/tests/sample-public-excerpt.html" \
  "$ROOT/tests/sample-proof.txt"

echo "== 4/4 本地浏览器无头测试（找不到浏览器则跳过） =="
if bash "$ROOT/scripts/run-headless.sh"; then
  :
else
  code=$?
  if [ "$code" -eq 2 ]; then
    echo "SKIP: 可用 scripts/serve.sh 启动后人工打开 tests/browser-tests.html"
  else
    exit "$code"
  fi
fi
