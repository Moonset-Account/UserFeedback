"""End-to-end tests for the ``cabinet_capacity.cli`` command line."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from cabinet_capacity.cli import main  # noqa: E402
from case_fixtures import repo_root  # noqa: E402

EXAMPLE = repo_root() / "examples" / "synthetic_cabinet.json"
SAMPLE_REPORT = repo_root() / "examples" / "sample_report.json"

BEST_PLACEMENT = [
    {"device_id": "D2", "sockets": ["SC2", "TB2"]},
    {"device_id": "D3", "sockets": ["SA1", "TC2"]},
    {"device_id": "D4", "sockets": ["SB1", "TA1"]},
    {"device_id": "D5", "sockets": ["SB2", "TA2"]},
]
# All-five same-phase arrangement that is over the N=6 A limit... N limit.
ALL5_OVER_N = [
    {"device_id": "D1", "sockets": ["SB1", "TB1"]},
    {"device_id": "D2", "sockets": ["SA2", "TA2"]},
    {"device_id": "D3", "sockets": ["SC1", "TC2"]},
    {"device_id": "D4", "sockets": ["SC2", "TC1"]},
    {"device_id": "D5", "sockets": ["SA1", "TA1"]},
]


class TestCliSolve(unittest.TestCase):
    def test_solve_writes_report_and_matches_committed_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.json"
            rc = main(["solve", str(EXAMPLE), "-o", str(out)])
            self.assertEqual(rc, 0)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["search"]["max_devices"], 4)
            self.assertFalse(report["search"]["truncated"])
            self.assertEqual(
                [p["device_id"] for p in report["best"]["placement"]],
                ["D2", "D3", "D4", "D5"],
            )
            # The committed sample report must be reproducible from the
            # shipped input with the current code (deterministic output).
            committed = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
            self.assertEqual(report, committed)

    def test_solve_idle_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "idle.json"
            rc = main(["solve", str(EXAMPLE), "--state", "idle", "-o", str(out)])
            self.assertEqual(rc, 0)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["search"]["state_id"], "idle")
            self.assertEqual(report["search"]["max_devices"], 5)

    def test_solve_json_stdout(self):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["solve", str(EXAMPLE), "--json"])
        self.assertEqual(rc, 0)
        report = json.loads(buf.getvalue())
        self.assertEqual(report["search"]["max_devices"], 4)

    def test_missing_input_returns_error_code(self):
        rc = main(["solve", str(repo_root() / "no-such-input.json")])
        self.assertEqual(rc, 2)


class TestCliEvaluate(unittest.TestCase):
    def test_evaluate_feasible_placement(self):
        with tempfile.TemporaryDirectory() as tmp:
            placement_path = Path(tmp) / "placement.json"
            placement_path.write_text(json.dumps({"placement": BEST_PLACEMENT}), encoding="utf-8")
            out = Path(tmp) / "eval.json"
            rc = main(["evaluate", str(EXAMPLE), "--placement", str(placement_path), "-o", str(out)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(payload["feasible"])
            self.assertEqual(payload["bottleneck"]["conductor"], "N")

    def test_evaluate_infeasible_placement_returns_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            placement_path = Path(tmp) / "bad_placement.json"
            placement_path.write_text(json.dumps(ALL5_OVER_N), encoding="utf-8")
            out = Path(tmp) / "eval_bad.json"
            rc = main(["evaluate", str(EXAMPLE), "--placement", str(placement_path), "-o", str(out)])
            self.assertEqual(rc, 1)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(payload["feasible"])
            n_peak = next(c for c in payload["cases"]
                          if c["scenario_id"] == "normal" and c["state_id"] == "peak")
            self.assertFalse(n_peak["conductors"]["N"]["within_limit"])

    def test_evaluate_bad_placement_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            placement_path = Path(tmp) / "placement.json"
            placement_path.write_text(json.dumps([{"device_id": "D1", "sockets": ["NOPE", "X"]}]),
                                      encoding="utf-8")
            rc = main(["evaluate", str(EXAMPLE), "--placement", str(placement_path)])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
