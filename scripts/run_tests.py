"""Test runner usable under ``python3 -I``.

The standard command remains:

    python3 -m unittest discover -s tests -v

Under the interpreter's isolated mode (``-I``) the workspace root is not on
``sys.path``; this runner adds it explicitly before delegating to discovery.

    python3 -I scripts/run_tests.py
"""

from __future__ import annotations

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
_TESTS = os.path.join(_ROOT, "tests")
sys.path.insert(0, _TESTS)

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=_TESTS)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
