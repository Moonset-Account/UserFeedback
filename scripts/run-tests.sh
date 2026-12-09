#!/usr/bin/env bash
# 一键核验：Node 纯逻辑单元测试 + 本地静态服务 + 本机 Chrome CDP 浏览器集成测试。
# 用法: bash scripts/run-tests.sh
# 环境变量:
#   PORT=8765            静态服务端口（默认 8765）
#   BASE_URL=...         复用已运行的静态服务时设置（设置后本脚本不再启动服务）
#   CHROME_BIN=...       指定 Chrome/Chromium 可执行文件
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORT="${PORT:-8765}"
BASE_URL="${BASE_URL:-http://127.0.0.1:${PORT}}"
SERVER_PID=""

cleanup() {
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "== [1/3] Node 纯逻辑单元测试（node --test） =="
# Node 20+ 对目录参数的处理随版本不同，这里显式展开测试文件。
node --test tests/unit/*.test.js

echo
echo "== [2/3] 静态服务检查 / 启动 =="
if BASE_URL="$BASE_URL" node -e '
  const url = process.env.BASE_URL + "/index.html";
  fetch(url).then(r => { if (!r.ok) process.exit(1); }).catch(() => process.exit(1));
' 2>/dev/null; then
  echo "检测到静态服务已在运行：$BASE_URL（复用）"
else
  echo "启动 python3 -m http.server 于 $BASE_URL ..."
  python3 -m http.server "$PORT" --bind 127.0.0.1 >/tmp/ime-candidate-static-server.log 2>&1 &
  SERVER_PID="$!"
  # 等待端口可用（最多约 10 秒）
  for _ in $(seq 1 50); do
    if BASE_URL="$BASE_URL" node -e 'fetch(process.env.BASE_URL+"/index.html").then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))' 2>/dev/null; then
      echo "静态服务已就绪。"
      break
    fi
    sleep 0.2
  done
fi

echo
echo "== [3/3] Chrome CDP 浏览器集成测试（真实浏览器 + 真实 DOM） =="
# run-browser-tests.mjs 会自动发现常见 Chrome/Chromium 路径，
# 并读取 CHROME_BIN 环境变量（路径含空格也安全，因为这里不做 shell 拼接）。
CHROME_BIN="${CHROME_BIN:-}" node tests/browser/run-browser-tests.mjs --base-url "$BASE_URL"

echo
echo "全部核验完成。"
