"""Command-line behaviour: exit codes, JSON output, and error handling."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from cabinet_planner.cli import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SWAP = os.path.join(ROOT, "examples", "swap_three_feeders.json")
FIVE = os.path.join(ROOT, "examples", "five_appliances.json")


def run_quiet(argv):
    """Run the CLI with stdout captured, so tests do not print reports."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(argv)
    return code, buffer.getvalue()


class CliExitCodes(unittest.TestCase):
    def test_planned_scenario_exits_zero(self):
        code, _ = run_quiet([SWAP])
        self.assertEqual(code, 0)

    def test_five_appliance_scenario_exits_zero(self):
        code, _ = run_quiet([FIVE])
        self.assertEqual(code, 0)

    def test_unsatisfiable_scenario_exits_one(self):
        data = {
            "feeders": [
                {"name": "A", "limits": {"0": 5}},
                {"name": "B", "limits": {"0": 5}},
            ],
            "sockets": [
                {"name": "A1", "feeder": "A", "phase": 0},
                {"name": "B1", "feeder": "B", "phase": 0},
            ],
            "appliances": [
                {
                    "name": "s",
                    "power": {"run": 9, "surge": 9},
                    "start": {"main": "A1", "standby": "B1"},
                    "target": {"main": "B1", "standby": "A1"},
                }
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(data, handle)
            path = handle.name
        try:
            code, _ = run_quiet([path])
            self.assertEqual(code, 1)
        finally:
            os.unlink(path)

    def test_missing_file_exits_two(self):
        code, _ = run_quiet(["/nonexistent/scenario.json"])
        self.assertEqual(code, 2)

    def test_malformed_json_exits_two(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write("{not json")
            path = handle.name
        try:
            code, _ = run_quiet([path])
            self.assertEqual(code, 2)
        finally:
            os.unlink(path)


class CliJson(unittest.TestCase):
    def test_json_payload_shape(self):
        code, output = run_quiet([SWAP, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["moves"], 6)
        self.assertEqual(len(payload["sequence"]), 6)
        self.assertEqual([m["slot"] for m in payload["sequence"]], [1, 2, 3, 4, 5, 6])
        self.assertIn("tightest", payload)
        self.assertIn("headroom", payload)
        # every slot has a headroom row, including start and settled
        self.assertEqual(len(payload["headroom"]), 8)


class CliAsSubprocess(unittest.TestCase):
    def test_module_invocation_matches_function(self):
        completed = subprocess.run(
            [sys.executable, "-m", "cabinet_planner.cli", SWAP, "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "ok")


if __name__ == "__main__":
    unittest.main()
