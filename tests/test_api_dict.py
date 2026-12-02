"""JSON/dict public API and the ``python -m stackmap`` CLI."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from stackmap import Program, verify, verify_dict
from stackmap.cli import main
from stackmap.errors import ProgramSpecError
from support import PARENTS

ROOT = Path(__file__).resolve().parent.parent

VALID_SPEC = {
    "entry": "entry",
    "hierarchy": PARENTS,
    "locals": ["int"],
    "blocks": {
        "entry": [
            {"op": "iconst", "value": 3},
            {"op": "iconst", "value": 4},
            {"op": "iadd"},
            {"op": "istore", "slot": 0},
            {"op": "iload", "slot": 0},
            {"op": "ireturn"},
        ],
    },
}

BAD_SPEC = {
    "entry": "entry",
    "hierarchy": PARENTS,
    "locals": ["int"],
    "blocks": {
        "entry": [
            {"op": "iload", "slot": 0},
            {"op": "ireturn"},
        ],
        # A second merge path that never writes slot 0.
        "other": [{"op": "goto", "target": "entry"}],
    },
}


class TestDictAPI(unittest.TestCase):
    def test_verify_dict_success_report_shape(self):
        report = verify_dict(VALID_SPEC)
        self.assertTrue(report["ok"], msg=report["conflicts"])
        self.assertEqual(report["entry"], "entry")
        self.assertEqual(report["reachable"], ["entry"])
        self.assertIn("entry", report["maps"])
        self.assertEqual(report["maps"]["entry"]["stack"], [])
        # Entry map is before the first instruction: slot 0 unwritten.
        self.assertEqual(report["maps"]["entry"]["locals"], ["unwritten"])
        self.assertEqual(report["stats"]["blocks_reachable"], 1)
        self.assertTrue(report["stats"]["converged"])
        self.assertIsNone(report["error"])

    def test_verify_dict_failure_includes_path(self):
        # Straight-line read of an unwritten slot is the defect.
        spec = {
            "hierarchy": PARENTS,
            "locals": ["int"],
            "blocks": {"entry": [{"op": "iload", "slot": 0}, {"op": "ireturn"}]},
        }
        report = verify_dict(spec)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"]["kind"],
                         "local_not_definitely_written")
        self.assertTrue(report["error"]["path"])
        self.assertEqual(report["error"]["path"][0]["block"], "entry")
        self.assertEqual(report["error"]["path"][-1]["op"], "iload")
        self.assertTrue(report["conflicts"])

    def test_verify_dict_malformed_spec_returns_spec_error(self):
        report = verify_dict({"blocks": {"entry": [{"op": "goto", "target": "x"}]}})
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"]["kind"], "program_spec_error")

    def test_verify_accepts_mapping_and_raises(self):
        with self.assertRaises(Exception):
            verify(BAD_SPEC)

    def test_program_round_trip_to_spec(self):
        program = Program.from_spec(VALID_SPEC)
        again = Program.from_spec(program.to_spec())
        self.assertEqual([i.op for i in program.instructions],
                         [i.op for i in again.instructions])
        self.assertEqual(program.entry, again.entry)


class TestCLI(unittest.TestCase):
    def _run_cli(self, spec: dict) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "program.json"
            path.write_text(json.dumps(spec), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(["verify", str(path)])
            payload = json.loads(buf.getvalue())
            return code, payload

    def test_cli_valid_program_exit_0(self):
        code, payload = self._run_cli(VALID_SPEC)
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertIn("maps", payload)

    def test_cli_invalid_program_exit_1_with_path(self):
        code, payload = self._run_cli(BAD_SPEC)
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["error"]["path"])

    def test_cli_missing_file_exit_2(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["verify", str(Path(tempfile.gettempdir()) / "does-not-exist-stackmap.json")])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(buf.getvalue())["ok"])

    def test_example_files_ship_and_pass(self):
        for name in ("loop_counter.json", "try_catch.json"):
            path = ROOT / "examples" / name
            if not path.exists():
                self.skipTest(f"example {name} not present")
            spec = json.loads(path.read_text(encoding="utf-8"))
            report = verify_dict(spec)
            self.assertTrue(report["ok"], msg=(name, report["conflicts"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
