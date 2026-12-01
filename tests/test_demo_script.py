"""端到端运行 scripts/demo_scenarios.py，确认演示脚本自带断言全部通过。"""

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "demo_scenarios.py")


class TestDemoScript(unittest.TestCase):
    def test_demo_scenarios_exit_zero_and_reports(self):
        proc = subprocess.run(
            [sys.executable, SCRIPT],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        self.assertIn("DEMO OK", proc.stdout)
        self.assertIn("共同作业假设成立", proc.stdout)
        self.assertIn("共同归属被排除", proc.stdout)
        self.assertIn("场景 5", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
