#!/usr/bin/env bash
# 一键核验：Node 用例 + 性能自检 + 本地静态服务 HTTP 冒烟（可选无头浏览器测试页）。
# 用法：bash scripts/verify.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORT="${VERIFY_PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"

echo "=========================================================="
echo " 1/4  Node 核心 + 边界测试（零依赖）"
echo "=========================================================="
node tests/run-tests.js

echo
echo "=========================================================="
echo " 2/4  前端核心性能 / 规模自检"
echo "=========================================================="
node scripts/perf.js

echo
echo "=========================================================="
echo " 3/4  启动本地静态服务并做 HTTP 冒烟"
echo "=========================================================="
python3 -m http.server "${PORT}" --bind 127.0.0.1 >"${TMPDIR:-/tmp}/feedback-static-server-${PORT}.log" 2>&1 &
SRV_PID=$!
cleanup() {
  kill "${SRV_PID}" 2>/dev/null || true
  wait "${SRV_PID}" 2>/dev/null || true
}
trap cleanup EXIT

# 等待端口起来（最多约 5 秒）
for _ in $(seq 1 25); do
  if curl -s -o /dev/null "${BASE}/index.html"; then break; fi
  sleep 0.2
done

PATHS=(
  "/"
  "/index.html"
  "/tests.html"
  "/styles.css"
  "/src/codec.js"
  "/src/meter.js"
  "/src/scenario.js"
  "/src/tracker.js"
  "/src/boundary.js"
  "/src/replay.js"
  "/src/ui.js"
  "/src/app.js"
  "/tests/harness.js"
  "/tests/cases.js"
  "/tests/dom-cases.js"
  "/tests/browser-entry.js"
  "/PROBLEM.md"
  "/README.md"
)

FAIL=0
for p in "${PATHS[@]}"; do
  code="$(curl -s -o /dev/null -w '%{http_code}' "${BASE}${p}")"
  if [ "${code}" = "200" ]; then
    printf '  200  %s\n' "${p}"
  else
    printf '  %s  %s  <-- 异常\n' "${code}" "${p}"
    FAIL=1
  fi
done

# 内容关键标记核验（确认返回的是本项目页面而非占位）
curl -fsS "${BASE}/index.html" | grep -q "仪表连续读数回放台" || { echo "index.html 内容标记缺失"; FAIL=1; }
curl -fsS "${BASE}/tests.html" | grep -q "tests/browser-entry.js" || { echo "tests.html 入口标记缺失"; FAIL=1; }

if [ "${FAIL}" -ne 0 ]; then
  echo "HTTP 冒烟失败"
  exit 1
fi
echo "HTTP 冒烟通过：全部入口与模块均为 200。"

echo
echo "=========================================================="
echo " 4/4  可选：无头浏览器运行 tests.html（若本机有 Chrome/Edge）"
echo "=========================================================="
CHROME_BIN=""
for candidate in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
  "/usr/bin/google-chrome" \
  "/usr/bin/chromium"; do
  if [ -x "${candidate}" ]; then CHROME_BIN="${candidate}"; break; fi
done

if [ -z "${CHROME_BIN}" ]; then
  echo "未发现 Chrome/Edge/Chromium，跳过无头浏览器步骤。"
  echo "请手动打开 ${BASE}/tests.html 查看浏览器测试结果（不影响 Node 核验结论）。"
else
  echo "使用浏览器：${CHROME_BIN}"
  DUMP="$(mktemp "${TMPDIR:-/tmp}/feedback-tests-dom.XXXXXX")"
  "${CHROME_BIN}" \
    --headless=new --disable-gpu --no-first-run --no-default-browser-check \
    --virtual-time-budget=15000 --dump-dom "${BASE}/tests.html" >"${DUMP}" 2>/dev/null || true
  if grep -q 'data-all-pass="true"' "${DUMP}"; then
    echo "无头浏览器 tests.html：全部通过 ✅"
    grep -o '全部通过 · [0-9]*/[0-9]*' "${DUMP}" | head -1 || true
  else
    echo "无头浏览器 tests.html 未出现全通过标记，转储文件：${DUMP}"
    echo "---- 摘要片段 ----"
    grep -E 'test-badge|test-item fail' "${DUMP}" | head -20 || true
    exit 2
  fi
  rm -f "${DUMP}"
fi

echo
echo "=========================================================="
echo " 核验完成：Node 测试、性能自检、HTTP 冒烟均通过。"
echo " 浏览器入口：${BASE}/index.html（静态服务由本脚本启动，退出后关闭）"
echo " 日常使用：npm run serve 然后打开 http://localhost:8000/"
echo "=========================================================="
