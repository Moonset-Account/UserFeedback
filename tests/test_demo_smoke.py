"""端到端冒烟：以子进程运行 examples/demo.py，确认演示脚本可复现主场景结论。"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "examples", "demo.py")


class DemoSmokeTests(unittest.TestCase):
    def test_demo_runs_and_reports_rejection(self):
        proc = subprocess.run(
            [sys.executable, "-I", DEMO],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            proc.returncode, 0,
            msg=f"demo 失败:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        output = proc.stdout
        self.assertIn("rejected_privacy", output)
        self.assertIn("candidate_contradicts_history", output)
        self.assertIn("受保护者 'a' 的可能值由 [1, 2] 被锁定为单一值 2", output)
        self.assertIn('"status": "rejected_privacy"', output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
