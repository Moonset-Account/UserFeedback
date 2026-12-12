#!/bin/zsh
cd "$(dirname "$0")"
for i in 1 2 3; do
  echo "--- run $i ---"
  /usr/local/bin/python3 verify.py > "scratch/vout_$i.log" 2>&1
  echo "exit=$?"
  tail -8 "scratch/vout_$i.log"
done
