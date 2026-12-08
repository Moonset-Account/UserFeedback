#!/usr/bin/env bash
#
# 一键本机核验（只访问 127.0.0.1，不联网、不安装任何东西）：
#   1. Node 纯逻辑冒烟测试
#   2. 启动本地静态服务
#   3. 用本机 Chrome headless 打开测试页并提取结果
#
# 用法：bash scripts/run-tests.sh
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"
TMPDIR="$(mktemp -d)"
trap 'kill "${SERVER_PID:-0}" 2>/dev/null; rm -rf "$TMPDIR"' EXIT

# ---------- 1. Node 冒烟 ----------
echo "== [1/3] Node 纯逻辑冒烟测试 =="
node "$ROOT/tests/node-smoke.js" || { echo "Node 冒烟测试失败"; exit 1; }

# ---------- 2. 静态服务 ----------
echo "== [2/3] 启动本地静态服务 127.0.0.1:${PORT} =="
python3 -I "$ROOT/scripts/serve.py" "$PORT" >/dev/null 2>"$TMPDIR/serve.log" &
SERVER_PID=$!

for _ in $(seq 1 50); do
  if curl -s -o /dev/null "$BASE/index.html"; then
    break
  fi
  sleep 0.1
done
if ! curl -s -o /dev/null "$BASE/index.html"; then
  echo "静态服务启动失败："
  cat "$TMPDIR/serve.log"
  exit 1
fi

# ---------- 3. Chrome headless ----------
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ ! -x "$CHROME" ]; then
  CHROME="$(command -v chromium 2>/dev/null || command -v google-chrome 2>/dev/null || true)"
fi
if [ -z "$CHROME" ] || [ ! -x "$CHROME" ]; then
  echo "未找到 Chrome/Chromium。可手动在浏览器打开：$BASE/tests/test.html"
  exit 2
fi

echo "== [3/3] Chrome headless 运行浏览器内 DOM 测试 =="
DUMP="$TMPDIR/dom.html"
run_chrome() {
  "$CHROME" \
    "$1" \
    --disable-gpu \
    --no-first-run \
    --no-default-browser-check \
    --user-data-dir="$TMPDIR/chrome-profile" \
    --virtual-time-budget=30000 \
    --dump-dom \
    "$BASE/tests/test.html" > "$DUMP" 2>/dev/null
}

# 优先新版 headless，失败（老版本 Chrome 不识别）时回退旧版
run_chrome "--headless=new" || run_chrome "--headless"
[ -s "$DUMP" ] || { echo "Chrome 未产出 DOM，可手动打开：$BASE/tests/test.html"; exit 2; }

# 提取 <title>TESTS x/y FAILED n</title>
TITLE="$(grep -o '<title>[^<]*</title>' "$DUMP" | head -n1 | sed 's/<[^>]*>//g')"
echo "结果标题: $TITLE"

echo
echo "---------------- 用例明细 ----------------"
# 提取每个用例行的 PASS/FAIL 与名称
python3 -I - "$DUMP" <<'PY'
import re
import sys

html = open(sys.argv[1], encoding="utf-8").read()
rows = re.findall(
    r'<div class="case (pass|fail)">\s*'
    r'<span class="tag">(PASS|FAIL)</span>\s*'
    r'<span class="name">([^<]*)</span>\s*'
    r'<span class="ms">[^<]*</span>'
    r'(?:\s*<div class="err">([^<]*)</div>)?\s*</div>',
    html, re.S)
if not rows:
    print("未能解析到用例输出，dump 片段：")
    print(html[:2000])
    sys.exit(3)
for cls, tag, name, err in rows:
    print("%s  %s" % (tag, name.strip()))
    if err and err.strip():
        print("      -> " + re.sub(r"\s+", " ", err).strip())
PY

echo "------------------------------------------"
case "$TITLE" in
  *"FAILED 0"*)
    echo "浏览器测试全部通过：$TITLE"
    exit 0
    ;;
  *)
    echo "浏览器测试存在失败或未正常完成：$TITLE"
    exit 1
    ;;
esac
