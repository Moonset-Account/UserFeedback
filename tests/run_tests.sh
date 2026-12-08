#!/usr/bin/env bash
# 一键运行真实浏览器端到端核验（纯标准库 + 本机 Chrome/Chromium）。
# 用法：bash tests/run_tests.sh [传给 e2e_check.py 的参数]
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 tests/e2e_check.py "$@"
