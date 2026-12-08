#!/usr/bin/env bash
# Static, interpreter-free integrity check.
# Verifies the synthetic fixture tree and the exact 64-byte size of every
# subtitle file using only find/wc. The functional assertions live in
# js/harness.js and run via run_tests.sh or the browser test page.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

scenarios="scenario-a scenario-b"
fail=0
for scenario in $scenarios; do
  for seg in seg1 seg2 seg3 seg4; do
    for lang in zh en; do
      f="data/$scenario/$seg/$lang.txt"
      if [ ! -f "$f" ]; then
        echo "MISSING $f"
        fail=1
        continue
      fi
      size=$(wc -c < "$f" | tr -d ' ')
      if [ "$size" != "64" ]; then
        echo "BAD SIZE $f -> $size (want 64)"
        fail=1
      fi
    done
  done
  if [ ! -f "data/$scenario/config.json" ]; then
    echo "MISSING data/$scenario/config.json"
    fail=1
  fi
done

total=$(find data -name '*.txt' | wc -l | tr -d ' ')
if [ "$total" != "16" ]; then
  echo "BAD COUNT: $total txt files (want 16)"
  fail=1
fi

if [ "$fail" -ne 0 ]; then
  echo "静态自检失败"
  exit 1
fi
echo "静态自检通过: 2 场景 x 4 段 x 2 语言 = 16 份字幕，每份恰好 64 字节 (合计 1024B，单场景 512B)"
