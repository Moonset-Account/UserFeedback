"""JSON 加载（含别名/默认组）与命令行端到端测试。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from interleave_scheduler.io import problem_from_dict, result_to_dict, load_problem
from interleave_scheduler import solve_problem


def run_cli(args, cwd=ROOT):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-m", "interleave_scheduler"] + args
    return subprocess.run(
        cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=60
    )


class JsonLoadingTests(unittest.TestCase):
    def test_full_schema_roundtrip(self):
        data = {
            "codewords": [
                {"id": 2, "symbols": 2, "deadline": 3, "max_erasures": 1},
                {"id": 1, "symbols": 1, "deadline": 2, "max_erasures": 0},
            ],
            "availability": {"0": ["B", "A"], "1": ["A"], "2": ["A", "B"]},
            "windows": [
                {"id": "w1", "line": "A", "start": 1, "length": 2},
            ],
            "groups": [{"id": "g1", "windows": ["w1"]}],
        }
        problem = problem_from_dict(data)
        # 码字按编号排序，与输入顺序无关。
        self.assertEqual([c.id for c in problem.codewords], [1, 2])
        w = problem.window_by_id["w1"]
        self.assertEqual((w.start, w.end), (1, 2))  # length=2 -> [1,2]
        self.assertEqual(problem.lines_at(0), ("B", "A"))  # 保留可用列表顺序

        result = solve_problem(problem)
        self.assertTrue(result.feasible)
        payload = result_to_dict(result)
        self.assertEqual(tuple(payload["codeword_order"]), result.schedule.word)
        # 序列化结果必须可 JSON 化。
        json.dumps(payload, ensure_ascii=False)

    def test_bare_group_lists_and_default_singleton_groups(self):
        data = {
            "codewords": [{"id": 1, "symbols": 1, "deadline": 0, "max_erasures": 0}],
            "availability": {"0": ["A"]},
            "windows": [
                {"id": "w1", "line": "A", "start": 0, "end": 0},
            ],
            "groups": [["w1"]],  # 裸列表组
        }
        problem = problem_from_dict(data)
        self.assertEqual(len(problem.groups), 1)
        self.assertEqual(problem.groups[0].windows, ("w1",))

        # 完全省略 groups -> 每个窗口一个单窗口组。
        data.pop("groups")
        problem2 = problem_from_dict(data)
        self.assertEqual([g.id for g in problem2.groups], ["group:w1"])

    def test_numeric_line_ids_and_string_slot_keys(self):
        data = {
            "codewords": [{"id": "1", "symbols": 1, "deadline": "0", "max_erasures": "0"}],
            "availability": {"0": [1, 2]},
            "windows": [{"id": "w", "line": 1, "start": 0, "end": 0}],
        }
        problem = problem_from_dict(data)
        self.assertEqual(problem.codewords[0].id, 1)
        self.assertEqual(problem.lines_at(0), ("1", "2"))
        self.assertTrue(problem.windows[0].covers(0, "1"))


class CliEndToEndTests(unittest.TestCase):
    def _write_payload(self, payload: dict) -> Path:
        tmp = tempfile.mkdtemp()
        path = Path(tmp) / "problem.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_cli_text_report_against_shipped_example(self):
        example = ROOT / "examples" / "sample_problem.json"
        self.assertTrue(example.exists())
        proc = run_cli([str(example)])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        out = proc.stdout
        self.assertIn("交织排程结果", out)
        self.assertIn("最短日程", out)
        self.assertIn("交织码字序列: [1, 1, 1, 2, 2]", out)
        self.assertIn("逐码字最坏擦除", out)
        self.assertIn("码字 1: 最坏擦除 1 个符号", out)
        self.assertIn("码字 2: 最坏擦除 1 个符号", out)
        # 重合窗口组 g_overlap={w1,w3} 与跨线路组 g_lines={w1,w2} 都要打印。
        self.assertIn("窗口组 g_overlap", out)
        self.assertIn("窗口组 g_lines", out)
        self.assertIn("w2@线路B[时隙2..3]", out)
        self.assertIn("w3@线路A[时隙2..3]", out)
        self.assertIn("同一符号只计一次", out)
        self.assertIn("总体结论: 全部窗口组下所有码字均在修复容量内", out)

    def test_cli_json_output(self):
        # 3 个符号、时隙0 两条线路 -> 至少需要 2 个时隙，最优完成时隙=1。
        payload = {
            "codewords": [{"id": 1, "symbols": 3, "deadline": 2, "max_erasures": 0}],
            "availability": {"0": ["A", "B"], "1": ["A", "B"]},
        }
        path = self._write_payload(payload)
        proc = run_cli([str(path), "--json"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["feasible"])
        self.assertEqual(data["finish_slot"], 1)
        self.assertEqual(len(data["schedule"]), 3)
        self.assertEqual(data["codeword_order"], [1, 1, 1])

    def test_cli_concurrent_two_symbols_in_one_slot(self):
        # 2 个符号 + 时隙0 两条线路 -> 最优完成时隙就是 0（同拍并发）。
        payload = {
            "codewords": [{"id": 1, "symbols": 2, "deadline": 0, "max_erasures": 0}],
            "availability": {"0": ["A", "B"]},
        }
        path = self._write_payload(payload)
        proc = run_cli([str(path), "--json"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["finish_slot"], 0)
        self.assertEqual({(e["slot"], e["line"]) for e in data["schedule"]},
                         {(0, "A"), (0, "B")})

    def test_cli_infeasible_exit_code_2(self):
        payload = {
            "codewords": [{"id": 1, "symbols": 2, "deadline": 1, "max_erasures": 0}],
            "availability": {"0": ["A"], "1": ["A"]},
            "windows": [{"id": "w", "line": "A", "start": 0, "end": 1}],
            "groups": [{"id": "g", "windows": ["w"]}],
        }
        path = self._write_payload(payload)
        proc = run_cli([str(path)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("未找到", proc.stdout)

    def test_cli_bad_input_exit_code_1(self):
        path = self._write_payload({"codewords": []})
        proc = run_cli([str(path)])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("失败", proc.stderr)

    def test_cli_reads_stdin_json(self):
        payload = {
            "codewords": [{"id": 7, "symbols": 1, "deadline": 0, "max_erasures": 0}],
            "availability": {"0": ["A"]},
        }
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "interleave_scheduler", "-"],
            cwd=str(ROOT), env=env,
            input=json.dumps(payload), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("码字7", proc.stdout)

    def test_load_example_file(self):
        example = ROOT / "examples" / "sample_problem.json"
        if example.exists():
            problem = load_problem(example)
            result = solve_problem(problem)
            self.assertTrue(result.feasible)
            self.assertEqual(result.schedule.last_slot, 3)


if __name__ == "__main__":
    unittest.main()
