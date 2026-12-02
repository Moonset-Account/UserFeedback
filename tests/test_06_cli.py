"""通过子进程实际运行 ``python3 -m cardjoin`` 验证 CLI 与 JSON 输出。"""

import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "cardjoin", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestCliDemo(unittest.TestCase):
    def test_default_demo_report(self):
        proc = run_cli()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("cardjoin 离线基数校验报告", proc.stdout)
        self.assertIn("★ 最小结果行数 min = 8", proc.stdout)
        self.assertIn("★ 最大结果行数 max = 14", proc.stdout)
        self.assertIn("最小端点(min)", proc.stdout)
        self.assertIn("最大端点(max)", proc.stdout)
        self.assertIn("multiplicity", proc.stdout)
        # 样表中应出现重数 4 的行（最大端点左表 a3 重数 4 / 最小端点右表...）
        self.assertIn("4", proc.stdout)

    def test_null_demo_shows_both_rules(self):
        proc = run_cli("null")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        # 第一段普通规则 min=max=1；第二段全列声明空值相等 min=max=2
        self.assertIn("min = 1", proc.stdout)
        self.assertIn("min = 2", proc.stdout)
        self.assertIn("NULL", proc.stdout)

    def test_json_output(self):
        proc = run_cli("--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["min_rows"], 8)
        self.assertEqual(payload["max_rows"], 14)
        self.assertEqual(
            [payload["minimum"]["left_sample"]["side"],
             payload["minimum"]["right_sample"]["side"]],
            ["left", "right"],
        )
        # 样表同时给出带重数行与展开行
        self.assertTrue(payload["maximum"]["left_sample"]["rows"])
        self.assertEqual(
            len(payload["maximum"]["left_sample"]["expanded"]),
            payload["maximum"]["left_sample"]["total_rows"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
