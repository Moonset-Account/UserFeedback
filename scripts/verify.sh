#!/bin/sh
# verify.sh — 一键本地核验（零外部依赖、零网络安装，仅访问 127.0.0.1）
# 1) Node 纯逻辑测试  2) 启动本地静态服务  3) headless Chrome 跑真实 DOM 测试
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
WORKDIR="$ROOT/.verify-tmp"
rm -rf "$WORKDIR"
mkdir -p "$WORKDIR"

echo "== [1/3] Node 纯逻辑测试 =="
node "$ROOT/tests/node-tests.mjs"

echo ""
echo "== [2/3] 启动本地静态服务（127.0.0.1，临时端口） =="
node "$ROOT/scripts/static-server.mjs" 0 >"$WORKDIR/server.log" 2>&1 &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true; rm -rf "$WORKDIR"' EXIT INT TERM

# 等待端口就绪
i=0
while [ "$i" -lt 50 ]; do
  if grep -q SERVER_READY "$WORKDIR/server.log" 2>/dev/null; then break; fi
  i=$((i + 1)); sleep 0.1
done
BASE=$(grep SERVER_READY "$WORKDIR/server.log" | awk '{print $2}')
if [ -z "$BASE" ]; then
  echo "静态服务启动失败："; cat "$WORKDIR/server.log"; exit 1
fi
echo "服务地址：$BASE"

echo ""
echo "== [3/3] headless Chrome 浏览器 DOM 测试 =="
PROFILE="$WORKDIR/chrome-profile"
DUMP="$WORKDIR/dom.html"
# 优先新版 headless，失败则回退旧版参数
if "$CHROME" --headless=new --disable-gpu --no-first-run \
    --user-data-dir="$PROFILE-new" --virtual-time-budget=8000 \
    --dump-dom "$BASE/tests/browser-tests.html" >"$DUMP" 2>"$WORKDIR/chrome.err"; then
  :
else
  "$CHROME" --headless --disable-gpu --no-first-run \
    --user-data-dir="$PROFILE-old" --virtual-time-budget=8000 \
    --dump-dom "$BASE/tests/browser-tests.html" >"$DUMP" 2>"$WORKDIR/chrome.err"
fi

if grep -q "BROWSER_TESTS_PASS" "$DUMP"; then
  grep -o 'BROWSER_TESTS_PASS [0-9]*/[0-9]*' "$DUMP" | head -1
  echo "浏览器测试全部通过。"
else
  echo "浏览器测试未通过，页面输出如下："
  cat "$DUMP"
  echo "---- chrome stderr ----"
  cat "$WORKDIR/chrome.err"
  exit 1
fi

echo ""
echo "== 附：核心逻辑浏览器版测试（14 项） =="
"$CHROME" --headless=new --disable-gpu --no-first-run \
  --user-data-dir="$PROFILE-core" --virtual-time-budget=5000 \
  --dump-dom "$BASE/tests/core-tests.html" >"$WORKDIR/core.html" 2>"$WORKDIR/core.err" || \
"$CHROME" --headless --disable-gpu --no-first-run \
  --user-data-dir="$PROFILE-core-old" --virtual-time-budget=5000 \
  --dump-dom "$BASE/tests/core-tests.html" >"$WORKDIR/core.html" 2>>"$WORKDIR/core.err"
if grep -q "CORE_TESTS_PASS" "$WORKDIR/core.html"; then
  grep -o 'CORE_TESTS_PASS [0-9]*/[0-9]*' "$WORKDIR/core.html" | head -1
else
  echo "核心逻辑测试未通过："; cat "$WORKDIR/core.html"; exit 1
fi

echo ""
echo "== 附：首页可访问性冒烟检查 =="
if ! "$CHROME" --headless=new --disable-gpu --no-first-run \
    --user-data-dir="$PROFILE-smoke" --virtual-time-budget=5000 \
    --dump-dom "$BASE/index.html" >"$WORKDIR/index.html" 2>/dev/null; then
  "$CHROME" --headless --disable-gpu --no-first-run \
    --user-data-dir="$PROFILE-smoke-old" --virtual-time-budget=5000 \
    --dump-dom "$BASE/index.html" >"$WORKDIR/index.html" 2>/dev/null
fi
if grep -q "惰性表单片段合并" "$WORKDIR/index.html"; then
  echo "首页渲染正常（标题与挂载点存在）。"
else
  echo "首页冒烟检查失败。"; exit 1
fi

echo ""
echo "全部核验通过。"
