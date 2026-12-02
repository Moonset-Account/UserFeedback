"""命令行入口的端到端测试（子进程真实执行 ``python3 -m eink_clear``）。"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "acceptance_spec.json"


class TestCli(unittest.TestCase):
    def test_acceptance_demo_prints_required_answer(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-m", "eink_clear"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        output = completed.stdout
        self.assertIn("题面验收场景", output)
        self.assertIn("序列: 深刷", output)
        self.assertIn("总耗时: 3", output)
        self.assertIn("最短公开按键序列: ('翻页',)", output)
        self.assertIn("('白', '白')", output)
        self.assertIn("('白', '黑')", output)

    def test_json_file_solve_and_diagnose(self) -> None:
        solve = subprocess.run(
            [sys.executable, "-m", "eink_clear", str(EXAMPLE)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(solve.returncode, 0, msg=solve.stderr)
        payload = json.loads(solve.stdout)
        self.assertTrue(payload["plan"]["ok"])
        self.assertEqual(payload["plan"]["cost"], 3)
        self.assertEqual(payload["plan"]["actions"], ["深刷"])
        self.assertTrue(payload["verification"]["safe"])

        diagnose = subprocess.run(
            [
                sys.executable,
                "-m",
                "eink_clear",
                str(EXAMPLE),
                "--diagnose",
                "快擦",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(diagnose.returncode, 0, msg=diagnose.stderr)
        payload = json.loads(diagnose.stdout)
        self.assertTrue(payload["distinguishable"])
        distinction = payload["distinction"]
        self.assertEqual(distinction["keys"], ["翻页"])
        self.assertEqual(
            {tuple(distinction["initial_a"]), tuple(distinction["initial_b"])},
            {("甲白",), ("乙白",)},
        )

    def test_diagnose_none_payload(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "eink_clear",
                str(EXAMPLE),
                "--diagnose",
                "深刷",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["distinguishable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
