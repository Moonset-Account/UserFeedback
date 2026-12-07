"""以子进程方式运行根目录 demo.py，验证文档中的演示命令真实可跑。"""

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "demo.py")


class TestDemoScript(unittest.TestCase):
    def test_demo_runs_and_reports_expected_outcomes(self):
        proc = subprocess.run(
            [sys.executable, DEMO],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            self.fail(
                f"demo.py 退出码 {proc.returncode}\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        self.assertIn("DEMO_OK", proc.stdout)
        self.assertIn("场景 1：正常核验", proc.stdout)
        self.assertIn("AUDIT_SEQUENCE_MISMATCH", proc.stdout)
        self.assertIn("CONTEXT_MISMATCH", proc.stdout)
        self.assertIn("PROOF_INVALID", proc.stdout)
        # 演示过程不得访问网络（脚本本身只导入标准库与本包）。
        self.assertEqual(proc.stderr.strip(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
