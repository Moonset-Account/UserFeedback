"""Tests for the ``python3 -m focus_review`` JSON CLI."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from focus_review.scenarios import build_master_roll  # noqa: E402


class CliTests(unittest.TestCase):
    def _run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "focus_review", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_summary_on_master_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "roll.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(build_master_roll().to_dict(), fh)
            proc = self._run_cli("review", path, "--summary")
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            self.assertIn("feasible: True", proc.stdout)
            self.assertIn("feasible gap widths: [5]", proc.stdout)
            self.assertIn("[UNIQUE] P1: possible=['S1']", proc.stdout)
            self.assertIn("[AMBIGUOUS] P3: possible=['S3', 'S4']", proc.stdout)

    def test_json_report_to_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_path = os.path.join(tmp, "roll.json")
            out_path = os.path.join(tmp, "report.json")
            with open(in_path, "w", encoding="utf-8") as fh:
                json.dump(build_master_roll().to_dict(), fh)
            proc = self._run_cli("review", in_path, "--output", out_path)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            with open(out_path, encoding="utf-8") as fh:
                report = json.load(fh)
            self.assertTrue(report["feasible"])
            self.assertEqual(report["possible_map"]["P7"], ["S7"])
            # Unique attribution carries the recomputable trajectory payload.
            p1 = next(a for a in report["attributions"] if a["photo_id"] == "P1")
            self.assertIsNotNone(p1["trajectory"])
            self.assertEqual(p1["trajectory"]["width"], 5)
            self.assertEqual(len(p1["trajectory"]["points"]), 1 + 3 + 4 + 6 + 3 + 6 + 2 + 5)

    def test_infeasible_input_returns_exit_code_2(self):
        bad = {
            "steps": [],
            "shutters": [{"shutter_id": "S", "time": 1.0}],
            "photos": [{"photo_id": "P", "candidate_shutters": ["S"]}],
            "gap_candidates": [1],
            "start_position_range": [0, 0],
        }
        # No steps => shutter lens position equals x0=0; no scale interval on
        # P, so this is actually feasible.  Force infeasibility via a scale
        # interval outside the only reachable position.
        bad["photos"][0]["scale_interval"] = [100, 100]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(bad, fh)
            proc = self._run_cli("review", path, "--summary")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("feasible: False", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
