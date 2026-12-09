#!/bin/sh
# 字节预算静态核验（只用 wc/awk，无需启动服务、无需解释器）。
set -eu
cd "$(dirname "$0")/.."

shell=$(wc -c < index.html | tr -d ' ')
core=$(wc -c < app/core/cred.js | tr -d ' ')
pa=$(wc -c < app/panels/ticket-a.js | tr -d ' ')
pb=$(wc -c < app/panels/ticket-b.js | tr -d ' ')
audit=$(wc -c < app/panels/audit.js | tr -d ' ')
panels=$((core + pa + pb))

echo "壳响应 index.html                     : ${shell} B   (预算 <= 4096)"
echo "共享核 app/core/cred.js               : ${core} B"
echo "面板 A app/panels/ticket-a.js         : ${pa} B"
echo "面板 B app/panels/ticket-b.js         : ${pb} B"
echo "两面板首次开启新增脚本合计             : ${panels} B   (预算 <= 15360)"
echo "第三面板 app/panels/audit.js（磁盘）  : ${audit} B   (壳层永不引用，HTTP 传输 = 0)"

rc=0
[ "$shell" -le 4096 ] || { echo "FAIL: 壳超预算"; rc=1; }
[ "$panels" -le 15360 ] || { echo "FAIL: 面板脚本超预算"; rc=1; }
if [ "$rc" -eq 0 ]; then echo "BUDGET OK"; fi
exit "$rc"
