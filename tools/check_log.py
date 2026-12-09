#!/usr/bin/env python3
"""核验服务器请求日志：内部校样请求应为零；列出全部图像请求便于核对
"每次冷打开从源站只取一份图像"。

用法：python3 -I tools/check_log.py [requests.log]
退出码 0 = 零内部校样请求，1 = 发现内部校样请求。
"""
import re
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "requests.log"

img_reqs, internal_reqs = [], []
with open(path, encoding="utf-8", errors="replace") as f:
    for line in f:
        if re.search(r"/internal/|proof", line, re.I):
            internal_reqs.append(line.rstrip())
        if re.search(r'GET /img/\S+\.(png|svg)', line):
            img_reqs.append(line.rstrip())

print(f"图像请求 {len(img_reqs)} 条：")
for l in img_reqs:
    print("  " + l)
print(f"内部校样请求 {len(internal_reqs)} 条（应为 0）")
for l in internal_reqs:
    print("  " + l)

sys.exit(1 if internal_reqs else 0)
