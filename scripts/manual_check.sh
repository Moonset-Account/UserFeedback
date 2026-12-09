#!/bin/zsh
# 手动核验脚本：用 curl 观察分块流式时序（需要先在另一个终端启动服务）。
#
#   终端 A：python3 server.py --port 8000
#   终端 B：./scripts/manual_check.sh
#
# 现象：
#   1) curl 立刻打印 head 块（含场次标题、状态提示），随后停顿；
#   2) 因 curl 不会执行页面 JS、不会发回执，服务端等满 400ms 后自动放行尾块；
#   3) 尾块含完整终稿、终止标记与 0 长度分块，响应结束。
set -euo pipefail

PORT="${1:-8000}"
BASE="http://127.0.0.1:${PORT}"

echo "--- 健康检查 ---"
curl -sS "${BASE}/healthz"; echo

echo
echo "--- 场次列表（合成数据） ---"
curl -sS "${BASE}/performances" | python3 -m json.tool

echo
echo "--- 流式场次页（观察先出标题、约 400ms 后出终稿的时间差） ---"
START=$(python3 -c 'import time;print(time.time())')
curl -sS -N "${BASE}/performance/night-mulberry" | while IFS= read -r line; do
  NOW=$(python3 -c 'import time;print(f"{time.time()-'"${START}"':.3f}s")')
  echo "[${NOW}] ${line}"
done

echo
echo "--- 服务端时序日志（head-sent / wait-end / tail-sent） ---"
curl -sS "${BASE}/server-log" | python3 -m json.tool
