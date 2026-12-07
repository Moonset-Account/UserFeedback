"""Tests for the ``python -m blocksolve`` command line interface."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = REPO_ROOT / "examples"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "blocksolve", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestCliDemo(unittest.TestCase):
    def test_demo_runs_and_verifies(self):
        proc = run_cli("demo")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("Demo verification passed", proc.stdout)
        self.assertIn("minimum block solves = 6", proc.stdout)


class TestCliSolve(unittest.TestCase):
    def test_recompute_example_json(self):
        proc = run_cli("solve", str(EXAMPLES / "recompute_demo.json"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["solve_count"], 6)
        self.assertEqual(payload["min_solves"], 6)
        self.assertTrue(payload["optimal"])
        self.assertEqual(payload["solution"]["0:0:0"], "1")
        self.assertEqual(payload["solution"]["0:0:1"], "-1/360")
        self.assertEqual(len(payload["steps"]), 6)

    def test_slots_override_to_four(self):
        proc = run_cli("solve", str(EXAMPLES / "recompute_demo.json"), "--slots", "4")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["slots"], 4)
        self.assertEqual(payload["solve_count"], 5)

    def test_trace_flag_writes_trace_to_stderr(self):
        proc = run_cli(
            "solve", str(EXAMPLES / "recompute_demo.json"), "--trace"
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("step  5: solve block 3", proc.stderr)
        self.assertIn("retain [1, 3]", proc.stderr)

    def test_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result.json"
            proc = run_cli(
                "solve", str(EXAMPLES / "recompute_demo.json"), "--out", str(out)
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["solve_count"], 6)

    def test_infeasible_example_exit_code_2(self):
        proc = run_cli("solve", str(EXAMPLES / "shared_diamond_infeasible.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("infeasible", proc.stderr)

    def test_missing_file_exit_code_2(self):
        proc = run_cli("solve", str(EXAMPLES / "does_not_exist.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("input error", proc.stderr)

    def test_direct_mode_without_slots(self):
        proc = run_cli("solve", str(EXAMPLES / "chain_direct.json"))
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "direct-unlimited")
        self.assertEqual(payload["solution"]["0:0:0"], "7/24")
        self.assertIn("block_values", payload)


if __name__ == "__main__":
    unittest.main()
