#!/usr/bin/env python3
"""Isolated-mode test entry point.

Run with:  python3 -I run_isolated_tests.py
The workspace is inserted into sys.path inside the script, so -I (which
omits cwd and user site-packages) still finds the local package only.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

loader = unittest.TestLoader()
suite = loader.discover("tests")
runner = unittest.TextTestRunner(verbosity=1)
result = runner.run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
