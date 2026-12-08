#!/usr/bin/env bash
# =============================================================================
# 一键本地核验（不联网、不安装依赖、只访问 127.0.0.1 与本机浏览器）：
#   1) Node 共享验收套件 + 重新生成并磁盘核验 exports/ 的 32 个组件导出物
#   2) 启动 python3 静态服务，核验所有入口资源 HTTP 200
#   3) 用本机 Chrome/Chromium headless 运行 tests/browser.html（真实浏览器引擎）
#   4) 用 headless Chrome 打开 index.html?autotest=1（真实 DOM + 按钮点击端到端）
#   5) 截取预览页与浏览器自检页截图到 verification/screenshots/
# 日志写入 verification/logs/。退出码非 0 表示存在失败项。
# 用法：bash scripts/verify.sh
# =============================================================================
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

LOG_DIR="$ROOT/verification/logs"
SHOT_DIR="$ROOT/verification/screenshots"
CHROME_PROFILE="$ROOT/verification/.chrome-profile"
mkdir -p "$LOG_DIR" "$SHOT_DIR" "$CHROME_PROFILE"

PASS_COUNT=0
FAIL_COUNT=0
TOTAL_STEPS=0

step_pass() {
  TOTAL_STEPS=$((TOTAL_STEPS + 1))
  PASS_COUNT=$((PASS_COUNT + 1))
  echo "[verify] PASS  $1"
}
step_fail() {
  TOTAL_STEPS=$((TOTAL_STEPS + 1))
  FAIL_COUNT=$((FAIL_COUNT + 1))
  echo "[verify] FAIL  $1"
}

# ---- 选择 Node：优先 nvm 中的现代版本，否则使用 PATH 上的 node ----
NODE_BIN="$(command -v node || true)"
for candidate in \
  "$HOME/.nvm/versions/node/v24.15.0/bin/node" \
  "$HOME/.nvm/versions/node/v22.0.0/bin/node" \
  "/opt/homebrew/bin/node" \
  "/usr/local/bin/node"; do
  if [ -x "$candidate" ]; then NODE_BIN="$candidate"; break; fi
done
if [ -z "$NODE_BIN" ]; then
  echo "[verify] 未找到 node，请先安装 Node.js (>=16)"
  exit 2
fi
echo "[verify] Node: $NODE_BIN ($("$NODE_BIN" --version 2>/dev/null || echo unknown))"

# ---- 选择本机浏览器 ----
CHROME_BIN=""
for candidate in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
  "/usr/bin/chromium" \
  "/usr/bin/chromium-browser" \
  "chromium" \
  "google-chrome"; do
  if [ -x "$candidate" ] || command -v "$candidate" >/dev/null 2>&1; then
    CHROME_BIN="$candidate"
    break
  fi
done
if [ -n "$CHROME_BIN" ]; then
  echo "[verify] Browser: $CHROME_BIN ($("$CHROME_BIN" --version 2>/dev/null | head -1 || echo unknown))"
else
  echo "[verify] 未找到 Chrome/Chromium/Edge；将跳过浏览器步骤（Node 套件仍完整执行）"
fi

PORT="${VERIFY_PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"

# =============================================================================
# 步骤 1：Node 套件 + 导出物磁盘核验
# =============================================================================
echo ""
echo "== 步骤 1/4：Node 验收套件与导出物核验 =="
"$NODE_BIN" scripts/run-tests.mjs 2>&1 | tee "$LOG_DIR/node-tests.log"
NODE_STATUS="${PIPESTATUS[0]}"
if [ "$NODE_STATUS" -eq 0 ]; then
  step_pass "Node 共享套件 + exports/ 磁盘核验（日志 verification/logs/node-tests.log）"
else
  step_fail "Node 验收套件/导出核验退出码 $NODE_STATUS（见 verification/logs/node-tests.log）"
fi

# ---- 步骤 1b：标准 node:test 运行器（复用同一套件；Node 18+ 才有内置 test runner） ----
NODE_VERSION="$("$NODE_BIN" --version 2>/dev/null || echo v0.0.0)"
NODE_MAJOR="$(printf '%s' "$NODE_VERSION" | sed 's/^v//' | cut -d. -f1)"
if [ "${NODE_MAJOR:-0}" -ge 18 ] 2>/dev/null; then
  echo ""
  echo "== 步骤 1b：node:test 标准运行器（tests/core.test.mjs） =="
  "$NODE_BIN" --test tests/core.test.mjs 2>&1 | tee "$LOG_DIR/node-test-runner.log"
  NODE_TEST_STATUS="${PIPESTATUS[0]}"
  if [ "$NODE_TEST_STATUS" -eq 0 ]; then
    step_pass "node:test 标准运行器（19 个注册用例）通过（日志 verification/logs/node-test-runner.log）"
  else
    step_fail "node:test 运行器退出码 $NODE_TEST_STATUS（见 verification/logs/node-test-runner.log）"
  fi
else
  echo "[verify] $NODE_VERSION 不支持内置 node:test（需 Node 18+），跳过标准运行器；自定义 runner 已完整覆盖。"
fi

# =============================================================================
# 步骤 2：静态服务 + HTTP 可达性
# =============================================================================
echo ""
echo "== 步骤 2/4：本地静态服务与资源可达性 =="
python3 -m http.server "$PORT" --bind 127.0.0.1 >"$LOG_DIR/http-server.log" 2>&1 &
SERVER_PID=$!
cleanup_server() { kill "$SERVER_PID" 2>/dev/null || true; }
trap cleanup_server EXIT

READY=0
for _ in $(seq 1 40); do
  if curl -sf -o /dev/null "$BASE/index.html"; then READY=1; break; fi
  sleep 0.25
done
if [ "$READY" -eq 1 ]; then
  step_pass "静态服务已在 $BASE 就绪（python3 -m http.server）"
else
  step_fail "静态服务未就绪（见 verification/logs/http-server.log）"
fi

HTTP_FILES=(
  "index.html"
  "tests/browser.html"
  "tests/browser-run.js"
  "tests/suite.mjs"
  "tests/core.test.mjs"
  "src/app.js"
  "src/data.js"
  "src/slot-engine.js"
  "src/export.js"
  "src/styles.css"
  "exports/share-components.export.json"
  "exports/share-components.swapped.export.json"
  "exports/MANIFEST.json"
)
for file in "${HTTP_FILES[@]}"; do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$BASE/$file" || echo 000)"
  if [ "$code" = "200" ]; then
    step_pass "HTTP 200 $file"
  else
    step_fail "HTTP $code $file"
  fi
done

# =============================================================================
# 步骤 3/4：Chrome headless 浏览器套件 + 页面 autotest
# =============================================================================
if [ -n "$CHROME_BIN" ]; then
  CHROME_FLAGS=(
    --headless=new
    --disable-gpu
    --no-first-run
    --no-default-browser-check
    --disable-extensions
    --disable-background-networking
    --no-sandbox
    --user-data-dir="$CHROME_PROFILE"
    --virtual-time-budget=10000
  )

  echo ""
  echo "== 步骤 3/4：真实浏览器执行共享套件 tests/browser.html =="
  "$CHROME_BIN" "${CHROME_FLAGS[@]}" --dump-dom "$BASE/tests/browser.html" \
    >"$LOG_DIR/browser-suite.dom.html" 2>"$LOG_DIR/chrome-browser.log"
  if grep -q 'BROWSER_SUITE_RESULT: PASS' "$LOG_DIR/browser-suite.dom.html"; then
    SUMMARY_LINE="$(grep -o 'BROWSER_SUITE_RESULT: PASS（[^<]*' "$LOG_DIR/browser-suite.dom.html" | head -1)"
    step_pass "Chrome 浏览器内共享套件通过（${SUMMARY_LINE:-PASS}）"
  else
    step_fail "Chrome 浏览器内共享套件未通过（见 verification/logs/browser-suite.dom.html 与 chrome-browser.log）"
  fi

  echo ""
  echo "== 步骤 4/4：index.html?autotest=1 真实 DOM/点击端到端场景 =="
  "$CHROME_BIN" "${CHROME_FLAGS[@]}" --dump-dom "$BASE/index.html?autotest=1" \
    >"$LOG_DIR/autotest.dom.html" 2>"$LOG_DIR/chrome-autotest.log"
  if grep -q 'AUTOTEST_RESULT: PASS' "$LOG_DIR/autotest.dom.html"; then
    SUMMARY_LINE="$(grep -o 'AUTOTEST_RESULT: PASS（[^<]*' "$LOG_DIR/autotest.dom.html" | head -1)"
    step_pass "页面端到端 autotest 通过（${SUMMARY_LINE:-PASS}）"
  else
    step_fail "页面 autotest 未通过（见 verification/logs/autotest.dom.html 与 chrome-autotest.log）"
  fi

  # ---- 截图证据（不影响判定） ----
  echo ""
  echo "== 截取预览页与浏览器自检页截图 =="
  "$CHROME_BIN" --headless=new --disable-gpu --no-first-run --no-default-browser-check \
    --no-sandbox --user-data-dir="$CHROME_PROFILE" --window-size=1440,1100 \
    --screenshot="$SHOT_DIR/preview.png" "$BASE/index.html" >"$LOG_DIR/shot-preview.log" 2>&1 || true
  "$CHROME_BIN" --headless=new --disable-gpu --no-first-run --no-default-browser-check \
    --no-sandbox --user-data-dir="$CHROME_PROFILE" --window-size=1440,1100 \
    --screenshot="$SHOT_DIR/browser-tests.png" "$BASE/tests/browser.html" >"$LOG_DIR/shot-browser.log" 2>&1 || true
  if [ -s "$SHOT_DIR/preview.png" ] && [ -s "$SHOT_DIR/browser-tests.png" ]; then
    step_pass "截图已生成 verification/screenshots/preview.png 与 browser-tests.png"
  else
    step_fail "截图生成失败（不影响功能判定，见 verification/logs/shot-*.log）"
  fi
else
  echo ""
  echo "== 跳过浏览器步骤（无可用浏览器） =="
fi

# =============================================================================
# 汇总
# =============================================================================
cleanup_server
trap - EXIT

echo ""
echo "================================================================"
echo " 核验汇总：$PASS_COUNT 步通过，$FAIL_COUNT 步失败（共 $TOTAL_STEPS 步）"
echo " 日志目录：$LOG_DIR"
echo " 截图目录：$SHOT_DIR"
echo "================================================================"

if [ "$FAIL_COUNT" -gt 0 ]; then
  echo "结果：VERIFY FAILED"
  exit 1
fi
echo "结果：VERIFY ALL PASSED"
exit 0
