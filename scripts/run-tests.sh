#!/usr/bin/env bash
# 一键：启动本地静态服务并运行零依赖 CDP 真实浏览器测试。
# 如需指定浏览器：CHROME_BIN=/path/to/Chrome bash scripts/run-tests.sh
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${WORKSPACE_DIR}"
exec node tests/run-cdp.mjs
