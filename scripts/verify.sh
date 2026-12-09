#!/usr/bin/env bash
# verify.sh —— 本题一键核验（macOS / Linux，仅需 Node 18+ 与 curl；浏览器步骤可选）。
# 步骤：
#   1. 生成合成样本 samples/raw-audio.pcm + manifest.json（幂等）
#   2. 运行 Node 测试套件（核心/边界/性能 + 进程内 HTTP Range 端到端 + serve CLI 子进程）
#   3. 启动 scripts/serve.mjs 静态服务，curl 核验入口、清单、Range 206
#   4. 若本机有 Chrome/Chromium，运行无头浏览器 CDP 自检（tests/browser.html + 入口页冒烟）；
#      找不到浏览器时该步标记 skip，不影响 Node/curl 核验结论。
#   5. 打印服务端 JSONL 访问日志中的 PCM Range 记录
# 全程只访问 127.0.0.1，只使用合成输入；不联网安装、不访问外部目标。
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PORT="${PORT:-8123}"
BASE="http://127.0.0.1:${PORT}"
TMP_DIR="${TMPDIR:-/tmp}"
TMP_DIR="${TMP_DIR%/}"
LOG_FILE="$TMP_DIR/audition-verify.$$.log"
RANGE_BODY="$TMP_DIR/audition-range.$$.body"
SERVER_PID=""

cleanup() {
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  rm -f "$LOG_FILE" "$RANGE_BODY"
}
trap cleanup EXIT INT TERM

line() { printf '\n========== %s ==========\n' "$*"; }
fail() { echo "VERIFY FAILED: $*" >&2; exit 1; }

command -v node >/dev/null 2>&1 || fail "未找到 node（需要 Node 18+）"
command -v curl >/dev/null 2>&1 || fail "未找到 curl"

line "[1/5] 生成合成样本"
node scripts/generate-sample.mjs || fail "生成样本失败"
test -s samples/raw-audio.pcm || fail "samples/raw-audio.pcm 未生成"
test "$(wc -c < samples/raw-audio.pcm | tr -d ' ')" = "28800" || fail "PCM 长度应为 28800"

line "[2/5] Node 测试套件"
node --test tests/audition.test.mjs tests/serve-cli.test.mjs || fail "Node 测试未全部通过"

line "[3/5] 启动本地静态服务 ${BASE}"
node scripts/serve.mjs --port "$PORT" >"$LOG_FILE" 2>&1 &
SERVER_PID=$!
READY=0
for _ in $(seq 1 50); do
  if curl -sf -o /dev/null "$BASE/"; then READY=1; break; fi
  sleep 0.2
done
[ "$READY" = "1" ] || { echo "--- server log ---"; cat "$LOG_FILE"; fail "静态服务未就绪"; }

curl -sf "$BASE/" | grep -q '相邻试听点' || fail "首页缺少题面入口内容"
echo "  [ok] 首页 / 可访问且包含题面"

curl -sf "$BASE/samples/manifest.json" | grep -q '"coveredBytes": 4224' || fail "manifest coveredBytes != 4224"
echo "  [ok] manifest.json coveredBytes=4224"

RANGE_HEADERS="$(curl -s -D - -o "$RANGE_BODY" -H 'Range: bytes=0-383' "$BASE/samples/raw-audio.pcm")"
echo "$RANGE_HEADERS" | grep -q 'HTTP/1.1 206' || fail "Range 请求未返回 206：$RANGE_HEADERS"
echo "$RANGE_HEADERS" | grep -qi 'Content-Range: bytes 0-383/28800' || fail "Content-Range 不正确：$RANGE_HEADERS"
BODY_SIZE="$(wc -c < "$RANGE_BODY" | tr -d ' ')"
[ "$BODY_SIZE" = "384" ] || fail "Range 响应体应为 384 字节，实际 $BODY_SIZE"
echo "  [ok] Range bytes=0-383 → 206 Content-Range: bytes 0-383/28800，body=384B"

# 非 Range 全量 GET 应返回 200 且 28800 字节
FULL_SIZE="$(curl -s "$BASE/samples/raw-audio.pcm" | wc -c | tr -d ' ')"
[ "$FULL_SIZE" = "28800" ] || fail "全量 GET 字节数异常：$FULL_SIZE"
echo "  [ok] 全量 GET → 200，28800B"

line "[4/5] 无头浏览器自检（tests/browser.html + 入口页冒烟）"
node scripts/run-browser-tests.mjs
BROWSER_RC=$?
if [ "$BROWSER_RC" = "0" ]; then
  echo "  [ok] 浏览器自检与入口页冒烟全部通过"
elif [ "$BROWSER_RC" = "2" ]; then
  echo "  [skip] 本机未找到 Chrome/Chromium；请手动打开 $BASE/tests/browser.html，或设置 CHROME_BIN 后运行 npm run test:browser" >&2
else
  fail "浏览器自检失败（退出码 $BROWSER_RC）；Node 与 curl 核验已通过"
fi

line "[5/5] 服务端 PCM Range 请求日志（JSONL 摘录）"
grep 'raw-audio.pcm' "$LOG_FILE" | tail -24 || true

line "ALL VERIFICATION STEPS PASSED"
echo "浏览器入口：$BASE/"
echo "浏览器自检：$BASE/tests/browser.html"
echo "截图证据：$ROOT/verification/"
