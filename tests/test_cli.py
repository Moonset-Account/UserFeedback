"""Tests for the JSON scenario loader and the command-line entry point."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from atlas_guard.cli import main  # noqa: E402
from atlas_guard.fixtures import (  # noqa: E402
    canonical_acceptance_layout,
    cross_tenant_unrepairable_layout,
)
from atlas_guard.geometry import Fraction  # noqa: E402
from atlas_guard.model import dump_layout, load_layout  # noqa: E402


class JsonRoundTripTests(unittest.TestCase):
    def test_canonical_layout_round_trips_through_json(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scenario.json"
            dump_layout(canonical_acceptance_layout(), path)
            loaded = load_layout(path)
            self.assertEqual(loaded.name, canonical_acceptance_layout().name)
            self.assertEqual(len(loaded.placements), 4)
            sample = next(s for s in loaded.samples if s.sample_id == "sample-q34")
            self.assertEqual(sample.coord, (Fraction(3, 4), Fraction(1, 2)))
            self.assertEqual(sample.maps[1].a, Fraction(4))
            self.assertEqual(sample.maps[1].e, Fraction(-1, 2))
            self.assertEqual(len(loaded.free_rects), 2)

    def test_rational_string_schema(self):
        data = {
            "name": "hand-written",
            "levels": [{"level": 0, "width": 2, "height": 2}],
            "placements": [
                {"texture_id": "t", "tenant_id": "tenant", "level": 0,
                 "rect": {"x": 0, "y": 0, "w": 2, "h": 2},
                 "edge_rule": "clamp"},
            ],
            "samples": [
                {"sample_id": "s", "texture_id": "t",
                 "coord": ["1/3", "2/3"],
                 "maps": {"0": {"a": "3", "b": "0", "e": "0",
                                "c": "0", "d": "3", "f": "0"}},
                 "weight_ranges": {"0": ["0", "1"]}},
            ],
            "free_rects": [],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "hand.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            layout = load_layout(path)
            s = layout.samples[0]
            self.assertEqual(s.coord, (Fraction(1, 3), Fraction(2, 3)))
            self.assertTrue(s.weight_ranges[0].active)
            self.assertEqual(layout.placements[0].edge_rule, "clamp_to_edge")


class CliTests(unittest.TestCase):
    def test_cli_verify_and_plan_json(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            scenario = td / "scenario.json"
            out = td / "result.json"
            dump_layout(canonical_acceptance_layout(), scenario)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main([str(scenario), "--json-out", str(out)])
            self.assertEqual(rc, 0)
            text = buf.getvalue()
            self.assertIn("图集布局核验报告", text)
            self.assertIn("验收模式成立", text)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(payload["report"]["acceptance"]
                            ["matches_acceptance_pattern"])
            self.assertEqual(payload["plan"]["cost"], 4)
            self.assertTrue(payload["plan"]["feasible"])

    def test_gate_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            good = td / "good.json"
            bad = td / "bad.json"
            dump_layout(canonical_acceptance_layout(), good)
            dump_layout(cross_tenant_unrepairable_layout(), bad)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(good), "--gate", "--no-text"]), 0)
                self.assertEqual(main([str(bad), "--gate", "--no-text"]), 1)

    def test_module_entry_point_subprocess(self):
        with tempfile.TemporaryDirectory() as td:
            scenario = Path(td) / "scenario.json"
            dump_layout(canonical_acceptance_layout(), scenario)
            proc = subprocess.run(
                [sys.executable, "-m", "atlas_guard", str(scenario),
                 "--verify-only", "--no-text"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            # --no-text suppresses the report; run once without it for text.
            proc2 = subprocess.run(
                [sys.executable, "-m", "atlas_guard", str(scenario),
                 "--verify-only"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            self.assertIn("验收模式", proc2.stdout)
            self.assertIn("F0001", proc2.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
