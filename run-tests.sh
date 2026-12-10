#!/usr/bin/env bash
# 一次性核验脚本：
#   1) Node 内置 test runner：纯几何 14 项 + 控制器（最小 DOM 模拟层）15 项 + HTML 脚本检查 1 项
#   2) headless Chrome 加载本地静态服务上的 tests/browser-tests.html，
#      用真实 Blink 布局 / rAF / focus / click 跑 14 项浏览器测试，导出渲染后 DOM 解析结果
# 全程只绑定 127.0.0.1，不访问任何外部地址，不安装任何依赖。
set -euo pipefail

cd "$(dirname "$0")"
PORT="${1:-8123}"
BASE="http://127.0.0.1:${PORT}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE_DIR="$(mktemp -d)"
LOG_FILE="$(mktemp)"
DOM_FILE="$(mktemp)"

cleanup() {
  if [[ -n "${SERVER_PID:-}" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
  fi
  rm -rf "$PROFILE_DIR" "$LOG_FILE" "$DOM_FILE" || true
}
trap cleanup EXIT

echo "== 1/2 Node 测试（纯几何 14 项 + 控制器 15 项 + HTML 脚本检查 1 项） =="
node --test "tests/*.test.mjs"

echo
echo "== 2/2 headless Chrome 真实浏览器测试 =="

if [[ ! -x "$CHROME" ]]; then
  echo "未找到 Google Chrome，跳过浏览器自动化。"
  echo "可手动运行：python3 -m http.server $PORT --bind 127.0.0.1 后打开 $BASE/tests/browser-tests.html"
  exit 0
fi

python3 -m http.server "$PORT" --bind 127.0.0.1 >"$LOG_FILE" 2>&1 &
SERVER_PID=$!

# 等待服务就绪（最多约 5 秒）
for _ in $(seq 1 50); do
  if curl -s -o /dev/null "${BASE}/index.html"; then break; fi
  sleep 0.1
done

"$CHROME" \
  --headless=new \
  --disable-gpu \
  --no-first-run \
  --disable-extensions \
  --user-data-dir="$PROFILE_DIR" \
  --virtual-time-budget=10000 \
  --dump-dom \
  "${BASE}/tests/browser-tests.html" > "$DOM_FILE"

# 从渲染后的 DOM 提取测试摘要与每条用例结果
node --input-type=module -e '
import { readFileSync } from "node:fs";
const dom = readFileSync(process.argv[1], "utf8");
const summary = dom.match(/<div id="summary">([\s\S]*?)<\/div>/);
const block = /<div id="results"[^>]*>([\s\S]*?)<\/div>\s*<\/main>/.exec(dom);
const scope = block ? block[1] : dom;
const cases = [...scope.matchAll(/<div class="case (pass|fail)">[\s\S]*?<div class="name">([\s\S]*?)<\/div>\s*<div class="detail">([\s\S]*?)<\/div>/g)];
console.log(summary ? summary[1].trim() : "未找到摘要（页面脚本可能未执行）");
for (const [, status, name, detail] of cases) {
  const clean = (s) => s.replace(/<[^>]+>/g, "").trim();
  console.log(`${status === "pass" ? "✔" : "✖"} ${clean(name)}${clean(detail) ? "\n    " + clean(detail).replaceAll("\n", "\n    ") : ""}`);
}
const failed = (scope.match(/case fail/g) || []).length;
process.exit(failed === 0 && cases.length > 0 ? 0 : 1);
' "$DOM_FILE"
