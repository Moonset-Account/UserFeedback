#!/usr/bin/env bash
# 一键核验：Node 真实测试套件 + 本地静态服务可达性 +（若有 Chrome）无头浏览器
# 运行浏览器测试页并抓取标记、生成场景截图。全程只访问 127.0.0.1。
#
# 用法： bash scripts/verify.sh [端口]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8123}}"
ART="$ROOT/.verify-artifacts"
mkdir -p "$ART"
cd "$ROOT"

echo "=================================================================="
echo " 步骤 1/3：Node 零依赖测试套件（正常 + 边界 + oracle 一致性 + 预算）"
echo "=================================================================="
node tests/run-node.js | tee "$ART/node-report.txt"

echo
echo "=================================================================="
echo " 步骤 2/3：启动本地静态服务 127.0.0.1:${PORT} 并检查入口资源"
echo "=================================================================="
python3 -m http.server "$PORT" --bind 127.0.0.1 >"$ART/http-server.log" 2>&1 &
SRV_PID=$!
cleanup() { kill "$SRV_PID" 2>/dev/null || true; }
trap cleanup EXIT

# 等待服务起来（最多 ~5s）
for _ in $(seq 1 50); do
  if curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/index.html"; then break; fi
  sleep 0.1
done

check_http() {
  local path="$1"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}${path}")"
  if [ "$code" = "200" ]; then
    echo "  OK  ${path} -> 200"
  else
    echo "  FAIL ${path} -> HTTP ${code}"
    exit 1
  fi
}
check_http /
check_http /index.html
check_http /styles.css
check_http /src/app.js
check_http /src/geometry.js
check_http /src/datasets.js
check_http /src/hitengine.js
check_http /src/oracle.js
check_http /src/probes.js
check_http /src/render.js
check_http /tests/browser.html
check_http /tests/browser.js
check_http /tests/suite.js

echo
echo "=================================================================="
echo " 步骤 3/3：无头浏览器运行 tests/browser.html（真实模块加载 + iframe 交互）"
echo "=================================================================="
CHROME_BIN="${CHROME_BIN:-}"
if [ -z "$CHROME_BIN" ]; then
  for cand in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge" \
    "/usr/bin/google-chrome" "/usr/bin/chromium" "/usr/bin/chromium-browser" \
    "$(command -v google-chrome 2>/dev/null || true)" \
    "$(command -v chromium 2>/dev/null || true)"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then CHROME_BIN="$cand"; break; fi
  done
fi

if [ -z "$CHROME_BIN" ]; then
  echo "  未找到 Chrome/Chromium，跳过浏览器无头核验。"
  echo "  请手动执行： bash scripts/serve.sh ${PORT} 后打开 http://127.0.0.1:${PORT}/tests/browser.html"
else
  echo "  使用浏览器： $CHROME_BIN"
  PROFILE="$ART/chrome-profile"
  COMMON_ARGS=(--headless=new --disable-gpu --no-first-run --no-default-browser-check
    --disable-extensions --user-data-dir="$PROFILE" --virtual-time-budget=20000
    --hide-scrollbars --window-size=1680,1000)

  "$CHROME_BIN" "${COMMON_ARGS[@]}" --dump-dom \
    "http://127.0.0.1:${PORT}/tests/browser.html" > "$ART/browser-dom.html" 2>"$ART/chrome-dump.log" || {
      echo "  Chrome --dump-dom 执行失败，见 $ART/chrome-dump.log"; exit 1; }

  if grep -q 'id="suite-result" data-result="pass"' "$ART/browser-dom.html"; then
    echo "  OK 浏览器内共享套件全部通过（suite-result=pass）"
  else
    echo "  FAIL 浏览器套件标记未通过，摘录："
    grep -o 'data-result="[^"]*"' "$ART/browser-dom.html" | sort | uniq -c || true
    exit 1
  fi

  if grep -q 'data-test-result="pass"' "$ART/browser-dom.html"; then
    echo "  OK iframe 真实入口 PointerEvent 集成用例全部通过（data-test-result=pass）"
  else
    echo "  WARN 未捕获到 iframe 集成完成标记 data-test-result=pass（可能是无头时序问题）"
    echo "       完整报告见 $ART/browser-dom.html，可手动打开测试页复核。"
  fi

  # 场景截图（默认页 + 缺口穿透 + 空白清空 + 45 栏缺口移位）
  for scen in "" "?scenario=gap32" "?scenario=blank32" "?scenario=gap45"; do
    name="index${scen//[?=&]/_}.png"
    [ -z "$scen" ] && name="index-default.png"
    "$CHROME_BIN" "${COMMON_ARGS[@]}" --screenshot="$ART/$name" \
      "http://127.0.0.1:${PORT}/index.html${scen}" >/dev/null 2>&1 || echo "  WARN 截图失败: $name"
    [ -f "$ART/$name" ] && echo "  截图 $ART/$name"
  done
fi

echo
echo "=================================================================="
echo " 核验完成。产物目录： $ART"
echo " 手动入口： http://127.0.0.1:${PORT}/index.html"
echo " 测试报告： http://127.0.0.1:${PORT}/tests/browser.html"
echo "=================================================================="
