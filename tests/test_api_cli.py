"""Public API, JSON spec files and the ``python -m privacy_verify.cli`` entry."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import privacy_verify  # noqa: E402
from privacy_verify import analyze, load_problem, problem_from_dict  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

SPEC = {
    "name": "cli-headline",
    "dimensions": 2,
    "bounds": [[0, 9], [0, 9]],
    "sensitive": 0,
    "markers": [
        {"type": "interval", "weights": [1, 1], "lower": 4, "upper": 6, "label": "sum-bin"},
        {"type": "interval", "weights": [1, -1], "lower": 1, "upper": 3, "label": "diff-bin"},
    ],
}


class PublicApiTests(unittest.TestCase):
    def test_version_and_exports(self):
        self.assertIsInstance(privacy_verify.__version__, str)
        for name in (
            "analyze", "TemplateProblem", "IntervalMarker", "DistanceMarker",
            "problem_from_dict", "load_problem", "check_assignment", "marker_holds",
            "find_witness", "is_feasible", "PrivacyReport", "SubsetReport",
            "ConflictReport", "SensitiveValueReport",
        ):
            self.assertTrue(hasattr(privacy_verify, name), msg=f"missing public export {name}")

    def test_analyze_accepts_dict_and_problem_and_agrees(self):
        from privacy_verify import TemplateProblem, IntervalMarker

        report_dict = analyze(SPEC)
        problem = problem_from_dict(SPEC)
        report_obj = analyze(problem)
        self.assertEqual(report_dict.to_dict(), report_obj.to_dict())
        self.assertEqual(report_dict.status, "unique")
        self.assertEqual(report_dict.sensitive_value_unique, 3)

    def test_report_dict_is_json_serializable(self):
        report = analyze(SPEC)
        encoded = json.dumps(report.to_dict(), ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["status"], "unique")
        self.assertEqual(decoded["minimum_exposing_subset"]["indices"], [0, 1])
        self.assertEqual(decoded["sensitive_values"][0]["witness"][0], 3)

    def test_load_problem_from_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.json"
            path.write_text(json.dumps(SPEC), encoding="utf-8")
            problem = load_problem(path)
            self.assertEqual(problem.name, "cli-headline")
            report = analyze(problem)
            self.assertEqual(report.sensitive_value_unique, 3)

    def test_cli_json_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "spec.json"
            spec_path.write_text(json.dumps(SPEC), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "privacy_verify.cli", str(spec_path), "--json"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "unique")
            self.assertEqual(payload["sensitive_value_unique"], 3)

    def test_cli_human_readable_and_contradiction_exit_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "clash.json"
            clash = {
                "dimensions": 1,
                "bounds": [[0, 9]],
                "sensitive": 0,
                "markers": [
                    {"type": "interval", "weights": [1], "lower": 1, "upper": 2},
                    {"type": "interval", "weights": [1], "lower": 2, "upper": 3},
                ],
            }
            spec_path.write_text(json.dumps(clash), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "privacy_verify.cli", str(spec_path)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("contradictory", proc.stdout)
            self.assertIn("minimal conflict", proc.stdout)

    def test_cli_bad_spec_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "bad.json"
            spec_path.write_text("{not json", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "privacy_verify.cli", str(spec_path)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("error", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
