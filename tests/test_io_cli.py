"""JSON 题面加载、字典建树与命令行入口的测试。"""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from bagquery import check_equivalence, load_problem, problem_from_dict
from bagquery.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "mandated_case.json"


class TestJsonInput(unittest.TestCase):
    def test_load_fixture_and_find_expected_ce(self):
        domain, q1, q2 = load_problem(FIXTURE)
        self.assertEqual([t.name for t in domain.tables], ["L", "R"])
        self.assertEqual(domain.table("L").nullable, frozenset({"u"}))
        self.assertEqual(domain.table("L").unique_keys, (("k", "u"),))

        report = check_equivalence(domain, q1, q2)
        self.assertFalse(report.equivalent)
        ce = report.counterexample
        self.assertEqual(ce.vector, (2, 1))
        self.assertEqual(
            [(e.row, e.q1_count, e.q2_count) for e in ce.diff],
            [(("x", "y"), 2, 1)],
        )

    def test_problem_from_dict_roundtrip_and_json_safe_report(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        domain, q1, q2 = problem_from_dict(data)
        report = check_equivalence(domain, q1, q2)
        payload = report.to_dict()
        # 全部可 JSON 序列化（None -> null，元组 -> 列表）
        encoded = json.dumps(payload, ensure_ascii=False)
        self.assertIn('"equivalent": false', encoded)
        ce_json = payload["counterexample"]
        self.assertEqual(ce_json["vector"], [2, 1])
        self.assertEqual(ce_json["multiplicity_diff"][0]["row"], ["x", "y"])

    def test_name_resolution_ambiguous_column_raises(self):
        data = {
            "tables": [
                {"name": "L", "columns": ["k", "a"], "candidates": [[1, "x"]]},
                {"name": "R", "columns": ["k", "b"], "candidates": [[1, "y"]]},
            ],
            "queries": {
                "q1": {
                    "op": "project",
                    "columns": ["k"],  # join 输出中 k 出现两次，歧义
                    "child": {
                        "op": "join",
                        "on": [["k", "k"]],
                        "left": {"op": "scan", "table": "L"},
                        "right": {"op": "scan", "table": "R"},
                    },
                },
                "q2": {"op": "scan", "table": "L"},
            },
        }
        from bagquery.errors import QueryShapeError

        with self.assertRaises(QueryShapeError):
            problem_from_dict(data)

    def test_missing_queries_raises(self):
        from bagquery.errors import SpecError

        with self.assertRaises(SpecError):
            problem_from_dict({"tables": [
                {"name": "T", "columns": ["a"], "candidates": [[1]]}
            ]})


class TestCli(unittest.TestCase):
    def test_cli_check_human_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["check", str(FIXTURE)])
        output = buf.getvalue()
        # 该夹具存在差异，CLI 以退出码 1 表示“不等价”（判定结果本身已打印）
        self.assertEqual(code, 1)
        self.assertIn("发现差异（最小反例）", output)
        self.assertIn("(L#0=2, R#0=1)", output)
        self.assertIn("['x', 'y']: q1=2, q2=1", output)

    def test_cli_check_json_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["check", str(FIXTURE), "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["equivalent"])
        self.assertEqual(payload["counterexample"]["vector"], [2, 1])

    def test_cli_equivalent_case_exit_zero(self):
        import tempfile

        problem = {
            "tables": [
                {"name": "T", "columns": ["a"], "candidates": [[1], [2]],
                 "max_multiplicities": [1, 1]}
            ],
            "queries": {
                "q1": {"op": "project", "columns": [0],
                       "child": {"op": "scan", "table": "T"}},
                "q2": {"op": "project", "columns": [0],
                       "child": {"op": "project", "columns": [0],
                                 "child": {"op": "scan", "table": "T"}}},
            },
        }
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", encoding="utf-8", delete=False
        ) as handle:
            json.dump(problem, handle)
            path = handle.name
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["check", path])
        output = buf.getvalue()
        self.assertEqual(code, 0, msg=output)
        self.assertIn("约定输入范围内等价", output)
        self.assertIn("原始重数向量数", output)


if __name__ == "__main__":
    unittest.main()
