"""End-to-end test of the documented example script."""

import os
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, "examples", "two_notch_sample.py")


class TestExampleScript(unittest.TestCase):
    def test_demo_runs_and_all_checks_pass(self):
        proc = subprocess.run(
            [sys.executable, "-I", SCRIPT],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            proc.returncode, 0,
            msg=f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        self.assertIn("ALL CHECKS PASSED", proc.stdout)
        self.assertIn("confidential ring contained", proc.stdout)
        self.assertIn("passage", proc.stdout.lower())


if __name__ == "__main__":
    unittest.main()
