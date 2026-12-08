#!/usr/bin/env bash
# Full offline verification: regenerate synthetic fixtures, check exact file
# sizes, then run the shared assertion harness under Node against a real
# localhost static server. No network access, no package installation.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== 1/3 生成合成字幕数据 =="
python3 -I tools/generate_data.py "$ROOT"

echo
echo "== 2/3 校验每份字幕文件恰好 64 字节 =="
bad=0
count=0
while IFS= read -r f; do
  count=$((count + 1))
  size=$(wc -c < "$f" | tr -d ' ')
  if [ "$size" != "64" ]; then
    echo "BAD $f -> $size bytes"
    bad=1
  fi
done < <(find data -name '*.txt' -type f | sort)
echo "共 $count 份 .txt；全部为 64 字节: $([ "$bad" -eq 0 ] && echo yes || echo no)"
[ "$bad" -eq 0 ]

echo
echo "== 3/3 Node 端到端断言（真实 localhost HTTP 请求）=="
node tools/node_runner.mjs scenario-a scenario-b
