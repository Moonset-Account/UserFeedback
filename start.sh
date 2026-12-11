#!/usr/bin/env bash
# 稿笺查看器本地启动脚本（零依赖，仅需 Node >= 20；推荐 Node 24）。
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v node >/dev/null 2>&1; then
  echo "未找到 node，请先安装 Node.js（>=20）。" >&2
  exit 1
fi

# 首次运行自动生成精确体积的阅读包与合成样例（幂等）。
if [ ! -f packages/reader-a.pkg ] || [ ! -f fixtures/a-alpha.ms ]; then
  node tools/build.mjs
fi

PORT="${PORT:-8123}"
echo "打开浏览器访问: http://127.0.0.1:${PORT}/index.html"
exec node server/serve.mjs --port="${PORT}"
