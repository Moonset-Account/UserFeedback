"""JSON schema, serialization round-trips and the command-line interface."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import PrecheckRequest, precheck, validate_plan
from privacy_precheck.model import Plan

import fixtures as fx

ROOT = fx.root_dir()
EXAMPLES = [
    ("basic_add.json", True, "FEASIBLE"),
    ("shared_fork.json", True, "FEASIBLE"),
    ("mul_rounding.json", True, "FEASIBLE"),
    ("fork_branches.json", True, "FEASIBLE"),
    ("ten_node_graph.json", True, "FEASIBLE"),
    ("infeasible_precision.json", False, "precision_exceeded"),
    ("infeasible_alignment.json", False, "alignment_unreachable"),
]


class TestExampleFilesInProcess(unittest.TestCase):
    def test_all_examples_match_expected(self):
        for name, feasible, marker in EXAMPLES:
            with self.subTest(example=name):
                data = fx.load_example(name)
                res = precheck(data)
                self.assertEqual(res.feasible, feasible, msg=res.failure)
                payload = res.to_dict()
                # Must be strictly JSON-serializable (no NaN/Inf).
                text = json.dumps(payload, allow_nan=False)
                self.assertIn("feasible", text)
                if feasible:
                    self.assertTrue(res.plan.valid)
                    req = PrecheckRequest.from_dict(data)
                    self.assertEqual(validate_plan(req, res.plan), [])
                else:
                    self.assertEqual(res.failure.reason, marker)
                    self.assertIsNotNone(res.failure.first_exhausted)

    def test_plan_dict_roundtrip_validates(self):
        data = fx.load_example("shared_fork.json")
        req = PrecheckRequest.from_dict(data)
        res = precheck(req)
        self.assertTrue(res.feasible)
        plan2 = Plan.from_dict(json.loads(json.dumps(res.plan.to_dict())))
        self.assertEqual(validate_plan(req, plan2), [])
        self.assertEqual(plan2.cost, res.plan.cost)
        self.assertEqual(plan2.transform_count, res.plan.transform_count)


class TestNestedLevelRulesShape(unittest.TestCase):
    def test_level_rules_nested_schema(self):
        data = {
            "graph": {
                "nodes": [
                    {"id": "x", "kind": "input", "level": 3, "scale_exp": 10,
                     "abs_value": 2.0, "error_bound": 0.01},
                    {"id": "z", "kind": "input", "level": 2, "scale_exp": 10,
                     "abs_value": 1.0, "error_bound": 0.01},
                    {"id": "a", "kind": "add", "inputs": ["x", "z"]},
                ],
                "outputs": ["a"],
            },
            "rules": {
                "level_rules": {
                    "3": {"down": [{"id": "d32", "to_level": 2, "cost": 4.0}]},
                }
            },
            "tolerance": {"a": 0.05},
        }
        req = PrecheckRequest.from_dict(data)
        self.assertEqual([r.id for r in req.rules.down_rules], ["d32"])
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertEqual(res.plan.cost, 4.0)
        self.assertEqual(res.plan.transform_count, 1)


class TestCliSubprocess(unittest.TestCase):
    def _run_cli(self, *args, timeout=90):
        env = dict(os.environ)
        env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "privacy_precheck.cli", *args],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout,
        )

    def test_cli_feasible_and_infeasible_output(self):
        p = self._run_cli(os.path.join(ROOT, "examples", "basic_add.json"))
        self.assertEqual(p.returncode, 0, msg=p.stderr)
        self.assertIn("FEASIBLE", p.stdout)
        self.assertIn("validation: PASS", p.stdout)

        p2 = self._run_cli(os.path.join(ROOT, "examples", "infeasible_precision.json"))
        self.assertEqual(p2.returncode, 0, msg=p2.stderr)  # analysis ran
        self.assertIn("INFEASIBLE", p2.stdout)
        self.assertIn("precision_exceeded", p2.stdout)

    def test_cli_fail_on_infeasible_exit_code(self):
        p = self._run_cli(
            os.path.join(ROOT, "examples", "infeasible_alignment.json"),
            "--fail-on-infeasible",
        )
        self.assertEqual(p.returncode, 1, msg=p.stdout + p.stderr)
        p2 = self._run_cli(
            os.path.join(ROOT, "examples", "shared_fork.json"),
            "--fail-on-infeasible",
        )
        self.assertEqual(p2.returncode, 0, msg=p2.stderr)

    def test_cli_writes_full_result_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "result.json")
            p = self._run_cli(
                os.path.join(ROOT, "examples", "fork_branches.json"),
                "-o", out,
            )
            self.assertEqual(p.returncode, 0, msg=p.stderr)
            with open(out, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.assertTrue(payload["feasible"])
            self.assertEqual(payload["plan"]["cost"], 5.0)
            self.assertEqual(payload["plan"]["transform_count"], 2)
            self.assertTrue(payload["plan"]["valid"])

    def test_cli_missing_file_exit_2(self):
        p = self._run_cli(os.path.join(ROOT, "examples", "does_not_exist.json"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("error", p.stderr)


if __name__ == "__main__":
    unittest.main()
