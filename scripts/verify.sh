#!/usr/bin/env bash
# 图版浏览器 · 一键核验脚本（macOS / Linux，仅需 Node >= 20 与 Python 3）。
#
# 执行三层真实测试：
#   1) 核心汇合逻辑 / 选择状态机 / 请求计划 单元测试（node:test，零依赖）
#   2) 本地合成后端 HTTP 合同 + 纯静态服务合同（自动拉起 Python 服务）
#   3) 真实 Chrome/Chromium 端到端（CDP，零依赖）：
#      API 模式与纯静态模式各跑一遍，覆盖题面全部验收点与边界。
#
# 用法：bash scripts/verify.sh
# 可选：CHROME_BIN=/path/to/chrome bash scripts/verify.sh
set -u

cd "$(dirname "$0")/.." || exit 2
ROOT="$(pwd)"
ART_DIR="$ROOT/tests/browser/artifacts"
mkdir -p "$ART_DIR"

CORE_FILES="tests/unit/convergence.test.mjs tests/unit/selection.test.mjs tests/server/api.test.mjs"

echo "=============================================================="
echo " 图版浏览器 · 核验开始  $(date '+%Y-%m-%d %H:%M:%S')"
echo " 工作区: $ROOT"
echo " Node:   $(node --version 2>/dev/null || echo '未找到 node')"
echo " Python: $(python3 --version 2>&1)"
echo "=============================================================="

# ---------- Chrome 探测 ----------
CHROME_BIN="${CHROME_BIN:-}"
if [ -z "$CHROME_BIN" ] || [ ! -x "$CHROME_BIN" ]; then
  for candidate in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
    "$(command -v google-chrome 2>/dev/null || true)" \
    "$(command -v chromium 2>/dev/null || true)" \
    "$(command -v chromium-browser 2>/dev/null || true)"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      CHROME_BIN="$candidate"
      break
    fi
  done
fi
export CHROME_BIN

RC_CORE=0
RC_SMOKE=0
RC_E2E=0
BROWSER_SKIP=0

# ---------- 1+2) 单元与服务端合同 ----------
echo
echo "== [1/3] 核心单元 + 本地服务 HTTP 合同（node --test） =="
# shellcheck disable=SC2086
node --test $CORE_FILES 2>&1 | tee "$ART_DIR/unit-server-output.txt"
RC_CORE="${PIPESTATUS[0]:-0}"
echo "[core] exit=$RC_CORE"

# ---------- 3) 浏览器 E2E ----------
if [ -n "$CHROME_BIN" ]; then
  echo
  echo "== [2/3] Chrome CDP 冒烟 =="
  node --test tests/browser/chrome-smoke.test.mjs 2>&1 | tee "$ART_DIR/chrome-smoke-output.txt"
  RC_SMOKE="${PIPESTATUS[0]:-0}"
  echo "[smoke] exit=$RC_SMOKE"

  echo
  echo "== [3/3] Chrome 端到端（API + 纯静态两种模式，55 项断言） =="
  node --test tests/browser/e2e.test.mjs 2>&1 | tee "$ART_DIR/e2e-output.txt"
  RC_E2E="${PIPESTATUS[0]:-0}"
  echo "[e2e] exit=$RC_E2E"
else
  BROWSER_SKIP=1
  echo
  echo "!! 未找到 Chrome/Chromium（可设置 CHROME_BIN），跳过浏览器 E2E。"
  echo "   核心逻辑与 HTTP 合同仍由 [1/3] 覆盖；浏览器核验可在装有 Chrome 的机器上重跑本脚本。"
fi

# ---------- 汇总 ----------
echo
echo "=============================================================="
echo " 核验汇总"
echo "   核心单元 + 服务端合同 : $([ "$RC_CORE" -eq 0 ] && echo PASS || echo FAIL)"
if [ "$BROWSER_SKIP" -eq 0 ]; then
  echo "   Chrome 冒烟           : $([ "$RC_SMOKE" -eq 0 ] && echo PASS || echo FAIL)"
  echo "   Chrome E2E (双模式)   : $([ "$RC_E2E" -eq 0 ] && echo PASS || echo FAIL)"
else
  echo "   浏览器 E2E            : SKIP（无 Chrome）"
fi
echo " 详细日志与截图: $ART_DIR"
echo "=============================================================="

if [ "$RC_CORE" -ne 0 ]; then
  echo "结果: 失败（核心/服务端测试未通过）"
  exit 1
fi
if [ "$BROWSER_SKIP" -eq 0 ] && { [ "$RC_SMOKE" -ne 0 ] || [ "$RC_E2E" -ne 0 ]; }; then
  echo "结果: 失败（浏览器测试未通过）"
  exit 1
fi
echo "结果: 全部已执行的核验通过 ✅"
exit 0
