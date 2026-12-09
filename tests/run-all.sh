#!/usr/bin/env bash
# run-all.sh — 一键运行全部本地核验：
#   1) Node 零依赖单元/边界/性能测试
#   2) 生成 dist/public-print.html 与报告
#   3) 启动本地静态服务，Python 字节核验（含 HTTP 外发字节比对）
#   4) Chrome 无头浏览器真实环境测试
# 全程只访问 127.0.0.1，不联网安装任何依赖。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8123}"
cd "$ROOT"

echo "########## 1/4 Node 测试 ##########"
node tests/run-node-tests.mjs

echo
echo "########## 2/4 生成导出产物 ##########"
node scripts/generate-export.mjs

echo
echo "########## 3/4 启动静态服务并做 Python 字节核验 ##########"
SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null || true; fi
}
trap cleanup EXIT

if curl -fsS --max-time 2 "http://127.0.0.1:${PORT}/index.html" -o /dev/null 2>/dev/null; then
  echo "端口 ${PORT} 已有服务，复用。"
else
  python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$ROOT" >"${TMPDIR:-/tmp}/feedback-studio-all-http.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 50); do
    curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/index.html" -o /dev/null 2>/dev/null && break
    sleep 0.2
  done
fi

python3 tests/verify-bytes.py --check-url "http://127.0.0.1:${PORT}/dist/public-print.html"

echo
echo "########## 4/4 Chrome 无头浏览器测试 ##########"
PORT="$PORT" bash tests/run-browser-tests.sh

echo
echo "=========================================================="
echo " 全部核验通过。浏览器入口：http://127.0.0.1:${PORT}/index.html"
echo " 若服务由本脚本启动，退出脚本后已自动停止；手动运行：bash serve.sh"
echo "=========================================================="
