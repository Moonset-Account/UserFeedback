"""Tests for the JSON/CLI surface of the replay verifier."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cooling_maintenance import ReplayInputError, replay
from cooling_maintenance.cli import order_from_dict, render_text, result_to_dict

ROOT = Path(__file__).resolve().parent.parent

SHARED_ORDER = {
    "spin_up": 2,
    "units": [
        {"uid": "M1", "capacity": {"r1": 4}},
        {"uid": "M2", "capacity": {"r2": 4}},
        {"uid": "S", "capacity": {"r1": 4, "r2": 4}, "cell_limit": 4},
    ],
    "regions": {"r1": ["M1", "S"], "r2": ["M2", "S"]},
    "cabinets": [
        {"cid": "x", "region": "r1", "heat": [4, 4, 4, 4], "initial_margin": 0},
        {"cid": "y", "region": "r2", "heat": [4, 4, 4, 4], "initial_margin": 0},
    ],
    "switches": [{"unit": "M1", "cell": 0}, {"unit": "M2", "cell": 0}],
}


class JsonLoaderTests(unittest.TestCase):
    def test_round_trip_of_feasible_order(self):
        data = dict(SHARED_ORDER)
        data["units"] = [
            {"uid": "M1", "capacity": {"r1": 4}},
            {"uid": "S", "capacity": {"r1": 4, "r2": 4}, "cell_limit": 8},
        ]
        data["regions"] = {"r1": ["M1", "S"], "r2": ["S"]}
        data["cabinets"] = [
            {"cid": "x", "region": "r1", "heat": [4, 4], "initial_margin": 0},
            {"cid": "y", "region": "r2", "heat": [4, 4], "initial_margin": 0},
        ]
        data["switches"] = []

        order = order_from_dict(data)
        result = replay(order)
        payload = result_to_dict(result)

        self.assertTrue(payload["feasible"])
        self.assertEqual(payload["cells"][0]["cabinet_cooling"], {"x": 4, "y": 4})
        self.assertEqual(payload["min_margin"], 0)
        self.assertEqual(payload["min_margin_at"], ["x", 0])
        self.assertEqual(
            payload["cells"][0]["unit_to_region"],
            [
                {"unit": "M1", "region": "r1", "cooling": 4},
                {"unit": "S", "region": "r2", "cooling": 4},
            ],
        )

    def test_infeasible_order_payload_has_failure(self):
        order = order_from_dict(SHARED_ORDER)
        result = replay(order)
        payload = result_to_dict(result)

        self.assertFalse(payload["feasible"])
        self.assertEqual(payload["failure"]["cell"], 0)
        self.assertEqual(payload["failure"]["region"], "r2")
        self.assertEqual(payload["failure"]["cabinet"], "y")
        self.assertEqual(payload["cells"], [])

    def test_invalid_dict_rejected(self):
        data = dict(SHARED_ORDER)
        data["units"] = [{"uid": "M1", "capacity": {"r1": -2}}]
        with self.assertRaises(ReplayInputError):
            order_from_dict(data)

    def test_missing_required_key_raises(self):
        with self.assertRaises(KeyError):
            order_from_dict(
                {
                    "units": [{"uid": "A", "capacity": {"r1": 2}}],
                    "regions": {"r1": ["A"]},
                    "cabinets": [{"cid": "c1", "region": "r1", "heat": [1]}],
                }
            )


class RenderTests(unittest.TestCase):
    def test_render_feasible_mentions_min_margin(self):
        result = replay(
            order_from_dict(
                {
                    "units": [{"uid": "A", "capacity": {"r1": 4}}],
                    "regions": {"r1": ["A"]},
                    "cabinets": [
                        {"cid": "c1", "region": "r1", "heat": [2, 2], "initial_margin": 1}
                    ],
                }
            )
        )
        text = render_text(result)
        self.assertIn("feasible: yes", text)
        self.assertIn("min margin: 1 at cabinet c1 after cell 0", text)

    def test_render_failure_mentions_first_point(self):
        result = replay(order_from_dict(SHARED_ORDER))
        text = render_text(result)
        self.assertIn("feasible: no", text)
        self.assertIn("first failure: cell 0, region 'r2'", text)


class CommandLineTests(unittest.TestCase):
    def _run(self, payload, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "order.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-m", "cooling_maintenance", str(path), *extra],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_cli_exit_code_zero_when_feasible(self):
        feasible = {
            "units": [{"uid": "A", "capacity": {"r1": 4}}],
            "regions": {"r1": ["A"]},
            "cabinets": [
                {"cid": "c1", "region": "r1", "heat": [2], "initial_margin": 0}
            ],
        }
        proc = self._run(feasible)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("feasible: yes", proc.stdout)

    def test_cli_exit_code_one_when_infeasible_json(self):
        proc = self._run(SHARED_ORDER, "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["feasible"])
        self.assertEqual(payload["failure"]["cell"], 0)

    def test_cli_exit_code_two_on_bad_input(self):
        proc = self._run({"units": [], "regions": {}, "cabinets": []})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid order", proc.stderr)


if __name__ == "__main__":
    unittest.main()
