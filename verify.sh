#!/usr/bin/env bash
# 一键本地核验：
#   1) 重新生成确定性合成样例并校验落盘文件；
#   2) 运行 Node 测试套件（正常 + 边界 + 导入预算 + 数据最小化 + 性能）；
#   3) 启动 127.0.0.1 静态服务，核验所有浏览器入口与数据资源返回 200 且含关键内容。
# 不安装任何依赖、不访问网络。用法：bash verify.sh [端口]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"
PORT="${1:-${PORT:-8123}}"
BASE="http://127.0.0.1:${PORT}"

echo "=========================================================="
echo "[1/4] 生成并校验合成样例（确定性，无随机网络输入）"
echo "=========================================================="
node scripts/generate-fixtures.mjs
node scripts/generate-fixtures.mjs --check

echo
echo "=========================================================="
echo "[2/4] 运行 Node 测试：node --test test/core.test.mjs"
echo "=========================================================="
node --test test/core.test.mjs

echo
echo "=========================================================="
echo "[3/4] 启动本地静态服务 ${BASE}"
echo "=========================================================="
python3 -m http.server "$PORT" --bind 127.0.0.1 >/tmp/sealed-annotations-http.log 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

# 等待端口起来（最多约 5 秒）；首次连接拒绝属正常竞态，静默探测错误。
for _ in $(seq 1 50); do
  if curl -fsS -o /dev/null "${BASE}/index.html" 2>/dev/null; then break; fi
  sleep 0.1
done

fail=0
check_http() {
  local path="$1"; shift
  local expected="$1"; shift || true
  local body
  body="$(curl -fsS "${BASE}${path}")" || { echo "FAIL  HTTP 200 取不到 ${path}"; fail=1; return; }
  if [ -n "${expected:-}" ]; then
    if ! printf '%s' "$body" | grep -qF "$expected"; then
      echo "FAIL  ${path} 缺少关键内容：${expected}"
      fail=1
      return
    fi
  fi
  echo "PASS  ${path}（含 '${expected:-OK}'）"
}

echo
echo "=========================================================="
echo "[4/4] 核验浏览器入口与静态资源"
echo "=========================================================="
check_http "/index.html" "密封批注审稿台"
check_http "/review.html" "内部审稿页"
check_http "/public.html" "公开页"
check_http "/tests.html" "浏览器自检"
check_http "/assets/styles.css" ".marker-unreadable"
check_http "/src/core.js" "class KeyStore"
check_http "/src/review-page.js" "mountPage"
check_http "/src/public-page.js" "mountPage"
check_http "/test/browser-tests.js" "openPage"
check_http "/data/keys.json" "rawKeyHex"
check_http "/data/annotations.json" "sealed-annotations/v1"
check_http "/data/expected.json" "tag-corrupt"

echo
if [ "$fail" -ne 0 ]; then
  echo "核验未通过，请查看 /tmp/sealed-annotations-http.log"
  exit 1
fi

echo "----------------------------------------------------------"
echo "全部命令行核验通过。"
echo "浏览器人工/无头核验："
echo "  1. 打开 ${BASE}/  -> 进入内部审稿页 / 公开页 / 浏览器自检"
echo "  2. 自检页应显示“全部通过（N/N）”，其中包含两页 iframe 集成检查"
echo "  3. 可选无头 Chrome："
echo "     \"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\" \\"
echo "       --headless=new --disable-gpu --virtual-time-budget=15000 \\"
echo "       --dump-dom ${BASE}/tests.html | grep -E '全部通过|失败'"
echo "----------------------------------------------------------"
