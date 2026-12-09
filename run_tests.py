#!/usr/bin/env python3
"""One-command local verification: build, protocol tests, browser tests.

Run from the repository root:
    python3 -I run_tests.py
Everything stays on 127.0.0.1 with synthetic fixtures only.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run_python_unittest(module: str) -> bool:
    print(f"\n=== {module} ===", flush=True)
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName(module)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from tools import build as build_mod

    print("=== build ===", flush=True)
    info = build_mod.build()
    print("integrity token (51 ASCII bytes):", info["token"])

    ok = True
    ok &= run_python_unittest("tests.protocol_tests")

    node = shutil.which("node")
    if node:
        print("\n=== tests/script_guard_test.mjs ===", flush=True)
        proc = subprocess.run([node, "tests/script_guard_test.mjs"], cwd=ROOT)
        ok &= proc.returncode == 0
    else:
        print("\nnode not found; skipping script guard test")

    ok &= run_python_unittest("tests.browser_tests")
    print("\nALL CHECKS PASSED" if ok else "\nCHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
