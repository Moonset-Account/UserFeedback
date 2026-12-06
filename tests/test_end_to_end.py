"""端到端测试：JSON 往返、输出分离、CLI 子进程与 README 命令一致性。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publisher import (  # noqa: E402
    build_canonical_problem,
    build_demo_problem,
    problem_from_dict,
    problem_to_dict,
    publish,
    solution_to_dict,
)

REPO_ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestJsonRoundtrip(unittest.TestCase):
    def test_problem_and_solution_json_roundtrip(self):
        p = build_demo_problem()
        data = problem_to_dict(p)
        text = json.dumps(data, ensure_ascii=False)  # 所有 Fraction 已转 JSON 数
        restored = problem_from_dict(json.loads(text))
        s1 = publish(p)
        s2 = publish(restored)
        self.assertEqual(s2.feasible, s1.feasible)
        self.assertEqual(s2.plan.pattern, s1.plan.pattern)
        self.assertEqual(str(s2.cost), str(s1.cost))
        self.assertEqual(s2.auditor_mask, s1.auditor_mask)

        payload = solution_to_dict(s1)
        encoded = json.dumps(payload, ensure_ascii=False)
        again = json.loads(encoded)
        self.assertEqual(again["feasible"], True)
        self.assertEqual(again["cost"], 15)
        self.assertEqual(again["broadcast"]["sequence"], [None, 6, 3])
        self.assertEqual(again["auditor_only"]["size"], 5)

    def test_ascii_floor_dict_supported(self):
        data = {
            "floor": {"ascii": ["....."] * 5},
            "actual": [2, 2],
            "candidates": [[2, 2], [3, 2], [1, 2], [2, 3], [2, 1], [3, 3], [1, 1], [3, 4]],
            "k": 5,
            "landmarks": [
                {"id": "L1", "position": [4, 2], "sector_width_deg": 45, "error_cost": 1},
                {"id": "L2", "position": [2, 4], "sector_width_deg": 45, "error_cost": 2},
                {"id": "L3", "position": [4, 4], "sector_width_deg": 90, "error_cost": 3},
            ],
            "default_mute_cost": 0,
        }
        p = problem_from_dict(data)
        self.assertEqual(p.floor.cells, {(x, y) for x in range(5) for y in range(5)})
        sol = publish(p)
        # 字面免费静音 -> 全静音最优。
        self.assertEqual(sol.plan.pattern, (0, 0, 0))
        self.assertEqual(sol.anonymity_size, 8)


class TestVisitorAuditorSeparation(unittest.TestCase):
    def test_visitor_message_contains_no_auditor_info(self):
        sol = publish(build_demo_problem())
        payload = solution_to_dict(sol)
        message = payload["broadcast"]["visitor_message"]
        self.assertIn("【无障碍方位播报】", message)
        self.assertIn("第 6 号扇区", message)
        self.assertIn("第 3 号扇区", message)
        self.assertIn("已静音", message)
        # 访客文案不得出现审核区字样或候选坐标。
        self.assertNotIn("审核", message)
        self.assertNotIn("(2, 2)", message)
        self.assertNotIn("(1, 1)", message)
        # 审核集合在独立键下，且内容正确。
        auditor = payload["auditor_only"]["candidates"]
        self.assertEqual(
            auditor,
            [[2, 2], [1, 2], [2, 3], [2, 1], [1, 1]],
        )
        self.assertIn("不得放入访客播报", payload["auditor_only"]["warning"])


class TestCliSubprocess(unittest.TestCase):
    def _run(self, args, **kwargs):
        return subprocess.run(
            [sys.executable, *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=180,
            **kwargs,
        )

    def test_demo_module_command(self):
        proc = self._run(["-m", "publisher", "--demo"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("【无障碍方位播报】", proc.stdout)
        self.assertIn("策略 A", proc.stdout)
        self.assertIn("策略 B", proc.stdout)
        self.assertIn("审核员核对候选集合", proc.stdout)
        self.assertIn("方案模式", proc.stdout)
        self.assertIn("本地合成数据离线计算", proc.stdout)

    def test_root_demo_script(self):
        proc = self._run(["run_demo.py"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("策略 B", proc.stdout)

    def test_json_problem_cli_and_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            problem_path = Path(tmp) / "problem.json"
            out_path = Path(tmp) / "result.json"
            problem_path.write_text(
                json.dumps(problem_to_dict(build_canonical_problem(k=5)), ensure_ascii=False),
                encoding="utf-8",
            )
            proc = self._run(["-m", "publisher", str(problem_path), "-o", str(out_path)])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(out_path.exists())
            result = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(result["feasible"])
            self.assertEqual(result["broadcast"]["sequence"], [None, None, None])
            self.assertEqual(result["auditor_only"]["size"], 8)

            # 不带 -o 时结果打印到 stdout。
            proc2 = self._run(["-m", "publisher", str(problem_path)])
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            stdout_result = json.loads(proc2.stdout)
            self.assertEqual(stdout_result["auditor_only"]["size"], 8)

    def test_missing_problem_arg_exits_nonzero(self):
        proc = self._run(["-m", "publisher"])
        self.assertNotEqual(proc.returncode, 0)


class TestReadmeSync(unittest.TestCase):
    def test_readme_documents_required_commands_and_api(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("python3 -m unittest discover -s tests -v", readme)
        self.assertIn("python3 -m publisher --demo", readme)
        self.assertIn("publish(", readme)
        self.assertIn("auditor", readme.lower())
        self.assertIn("顺时针", readme)
        self.assertIn("整数边界射线", readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
