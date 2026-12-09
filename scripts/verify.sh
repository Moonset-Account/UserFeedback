#!/usr/bin/env bash
# scripts/verify.sh — one-command local verification for the card page.
#
# Runs, in order:
#   1. static source audit (exactly 2 top-level templates, no literal probes)
#   2. Node unit + boundary tests for the shared data/safety modules
#   3. the zero-dependency static server and HTTP reachability checks
#   4. the real Chrome/CDP browser test matrix (24..37 + boundaries + growth)
#
# Everything stays on localhost with synthetic inputs. No network installs.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORT="${VERIFY_PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"
FAILED=0

echo "=============================================================="
echo " 卡片两层结构说明页 · 本地核验"
echo " 工作区: $ROOT"
echo " 入口:   $BASE/index.html"
echo "=============================================================="

echo
echo "== 1/4 源码静态审计 =="
node scripts/audit-source.mjs || FAILED=1

echo
echo "== 2/4 Node 单元与边界测试（node:test，零依赖） =="
node --test tests/node/cards-data.test.mjs tests/node/source-audit.test.mjs || FAILED=1

echo
echo "== 3/4 启动本地静态服务并检查 HTTP 入口 =="
node scripts/serve.mjs --port "$PORT" > /tmp/card-verify-serve.log 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
}
trap cleanup EXIT

READY=0
for _ in $(seq 1 60); do
  if curl -fsS "$BASE/index.html" -o /dev/null 2>/dev/null; then
    READY=1
    break
  fi
  sleep 0.25
done

if [ "$READY" -eq 1 ]; then
  echo "  index.html                 -> HTTP 200"
else
  echo "  静态服务未就绪，日志如下："
  cat /tmp/card-verify-serve.log 2>/dev/null || true
  FAILED=1
fi

for path in "assets/styles.css" "assets/cards-data.js" "assets/safety.js" "assets/card-page.js" "tests/verify.html" "tests/verify.js"; do
  if curl -fsS "$BASE/$path" -o /dev/null 2>/dev/null; then
    echo "  $path -> HTTP 200"
  else
    echo "  $path -> 不可达"
    FAILED=1
  fi
done

echo
echo "== 4/4 真实浏览器测试（Headless Chrome + CDP） =="
VERIFY_BASE_URL="$BASE" node scripts/run-browser-tests.mjs || FAILED=1

echo
echo "=============================================================="
if [ "$FAILED" -eq 0 ]; then
  echo " VERIFY_ALL_PASS — 静态审计 / Node 测试 / 浏览器矩阵全部通过"
else
  echo " VERIFY_HAS_FAILURES — 请查看上方输出"
fi
echo " 手动浏览入口: $BASE/index.html"
echo " 浏览器用例页: $BASE/tests/verify.html"
echo "=============================================================="

exit "$FAILED"
