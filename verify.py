#!/usr/bin/env python3
"""Local verification entry point for the GPD tail-calibration task.

Usage::

    /usr/local/bin/python3 verify.py

It runs the project's unit tests (including the shipped ``S13`` fixture,
an independent 80-digit oracle sweep, edge/support cases and the speed
budget) and prints the observed values.  Exits non-zero on failure.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)

    print("-" * 70)
    print(
        f"ran={result.testsRun} failures={len(result.failures)} "
        f"errors={len(result.errors)} skipped={len(result.skipped)}"
    )
    ok = result.wasSuccessful()
    print("VERIFY:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
