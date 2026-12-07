"""Smoke tests for the command-line demo entry point."""

import contextlib
import io
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from envelope_plan.cli import main, render_demo  # noqa: E402


class TestCliDemo(unittest.TestCase):
    def test_render_demo_contains_key_results(self):
        output = render_demo()
        self.assertIn("保密档案封套分配", output)
        self.assertIn("最优期望邮资: 3", output)
        self.assertIn("全部约束通过 [OK]", output)
        self.assertIn("容量 2: 1/2", output)
        self.assertIn("容量 4: 1/2", output)
        # The budget lesson: all-large baseline is reported and is larger.
        self.assertIn("基线邮资: 5", output)

    def test_main_prints_and_returns_zero(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = main([])
        self.assertEqual(exit_code, 0)
        self.assertIn("最优期望邮资", buffer.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
