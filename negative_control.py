"""Confirm that verify.py fails on a deliberately buggy implementation."""
import os
import shutil
import subprocess
import sys
import tempfile

src_dir = os.path.dirname(os.path.abspath(__file__))
d = tempfile.mkdtemp(prefix="negctl-")
try:
    for name in ["N01.cpp", "common.hpp", "solution.cpp", "verify.py"]:
        shutil.copy(os.path.join(src_dir, name), d)
    shutil.copytree(os.path.join(src_dir, "tools"), os.path.join(d, "tools"))
    p = os.path.join(d, "common.hpp")
    s = open(p).read()
    original = s
    # Bug 1: the replaced stamp is never removed.
    s = s.replace("        clipped_add(live[r.slot], -1);\n", "")
    # Bug 2: the new stamp is not clipped to the grid.
    s = s.replace("const int x2 = r.X > side ? side : r.X;", "const int x2 = r.X;")
    s = s.replace("const int y2 = r.Y > side ? side : r.Y;", "const int y2 = r.Y;")
    assert s != original
    open(p, "w").write(s)
    r = subprocess.run(["/usr/local/bin/python3", os.path.join(d, "verify.py"), "--quick"],
                       capture_output=True, text=True, cwd=d)
    print("exit", r.returncode)
    for line in r.stdout.splitlines():
        if "FAIL" in line or "VERIFY" in line:
            print(line)
finally:
    shutil.rmtree(d, ignore_errors=True)
