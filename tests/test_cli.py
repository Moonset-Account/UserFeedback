"""CLI 子进程端到端测试：真实执行 ``python3 -m custody_acceptance``。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EXAMPLE = os.path.join(_ROOT, "examples", "acceptance_input.example.json")


def run_cli(*args, cwd=_ROOT):
    return subprocess.run(
        [sys.executable, "-m", "custody_acceptance", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestCli(unittest.TestCase):
    def test_example_text_report(self):
        proc = run_cli(_EXAMPLE)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("保管室线性分片", proc.stdout)
        self.assertIn("人数最少的差异规模为 1 人", proc.stdout)
        self.assertIn("c = 52", proc.stdout)
        self.assertIn("c = 50", proc.stdout)
        self.assertIn("甲", proc.stdout)

    def test_example_json_report(self):
        proc = run_cli(_EXAMPLE, "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["families_exactly_equal"])
        self.assertEqual(data["minimum_discrepancy_size"], 1)
        min_v = data["minimum_discrepancies"][0]
        self.assertEqual(min_v["subset"], ["甲"])
        self.assertEqual(min_v["discrepancy_kind"],
                         "reconstruction_without_approval")
        self.assertEqual(min_v["coefficients"]["coefficients"], [52, 50])

    def test_strict_exit_code_on_mismatch_and_match(self):
        # 示例用例存在差异 -> --strict 退出码 1
        bad = run_cli(_EXAMPLE, "--strict")
        self.assertEqual(bad.returncode, 1, msg=bad.stdout + bad.stderr)

        matching_spec = {
            "name": "CLI 精确一致",
            "prime": 101,
            "matrix": [[1, 1], [1, 2], [1, 4]],
            "holders": ["a", "b", "c"],
            "condition": {"op": "threshold", "k": 2,
                          "children": ["a", "b", "c"]},
        }
        with tempfile.TemporaryDirectory(dir=_ROOT) as tmp:
            path = os.path.join(tmp, "matching.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(matching_spec, f, ensure_ascii=False)
            good = run_cli(path, "--strict")
            self.assertEqual(good.returncode, 0, msg=good.stderr)
            self.assertIn("恰好相等", good.stdout)

    def test_bad_input_file_exit_code_2(self):
        with tempfile.TemporaryDirectory(dir=_ROOT) as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"prime": 15, "matrix": [[1]]}')
            proc = run_cli(path)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("输入错误", proc.stderr)

    def test_json_list_of_cases(self):
        cases = [
            {
                "name": "匹配用例",
                "prime": 7,
                "matrix": [[1, 1], [1, 2]],
                "holders": ["a", "b"],
                "condition": {"op": "threshold", "k": 2,
                              "children": ["a", "b"]},
            },
            {
                "name": "差异用例",
                "prime": 7,
                "matrix": [[1, 1], [1, 2]],
                "holders": ["a", "b"],
                "condition": {"op": "any", "children": ["a", "b"]},
            },
        ]
        with tempfile.TemporaryDirectory(dir=_ROOT) as tmp:
            path = os.path.join(tmp, "cases.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cases, f, ensure_ascii=False)
            proc = run_cli(path, "--json")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertIsInstance(data, list)
            self.assertEqual(len(data), 2)
            self.assertTrue(data[0]["families_exactly_equal"])
            self.assertFalse(data[1]["families_exactly_equal"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
