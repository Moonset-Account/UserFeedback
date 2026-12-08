#!/usr/bin/env python3
"""把 ES module 源码复制为临时 .mjs 文件并调用 node --check 做语法校验。"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = [
    "js/layout-counter.js",
    "js/data.js",
    "js/paginator.js",
    "js/measurer.js",
    "js/preview.js",
    "js/app.js",
    "tests/test.js",
]

with tempfile.TemporaryDirectory() as tmp:
    ok = True
    for rel in FILES:
        dst = os.path.join(tmp, rel.replace("/", "_").replace(".js", ".mjs"))
        shutil.copyfile(os.path.join(ROOT, rel), dst)
        proc = subprocess.run(["node", "--check", dst], capture_output=True, text=True)
        if proc.returncode != 0:
            ok = False
            print(f"FAIL {rel}\n{proc.stderr}")
        else:
            print(f"OK   {rel}")
    sys.exit(0 if ok else 1)
