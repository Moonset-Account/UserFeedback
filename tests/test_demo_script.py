"""以子进程实际运行 examples/demo.py，验证演示脚本可执行且覆盖全部场景。"""

import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEMO = os.path.join(ROOT, "examples", "demo.py")


class DemoScriptTests(unittest.TestCase):
    def test_demo_end_to_end_outputs_expected_evidence(self):
        proc = subprocess.run(
            [sys.executable, DEMO],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(
            proc.returncode, 0,
            msg=f"demo 退出码 {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        out = proc.stdout
        # 正常规划与签发的真实结果。
        self.assertIn("feasible=True", out)
        self.assertIn("总代价=6", out)
        self.assertIn("dev-origin->dev-relay-a", out)
        self.assertIn("ch-transit-shuttle", out)
        self.assertIn("cred-migration-authority-synth-0001", out)
        self.assertIn("MAC校验=True", out)
        # 四类题面拒绝码都必须由真实回放打印出来。
        for code in (
            "ENVELOPE_REPLAYED",
            "VERSION_MISMATCH",
            "REQUIRED_USAGE_DROPPED",
            "HISTORY_PROOF_CHAIN_BROKEN",
        ):
            self.assertIn(code, out, msg=f"demo 输出缺少 {code}\n{out}")
        # 交错场景断言通过的标志。
        self.assertIn("两类交错故障均被同一份回放报告捕获", out)
        self.assertIn("演示完成", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
