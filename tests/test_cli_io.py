"""Tests for JSON request parsing, report serialisation and the CLI."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.errors import RequestValidationError
from card_reviewer.io import (
    load_request,
    main,
    report_to_dict,
    request_from_dict,
    run_request,
)

EXAMPLES = ROOT / "examples"


class TestJsonIo(unittest.TestCase):
    def test_all_shipped_examples_parse_and_run(self):
        for name in (
            "mandated_leak_request.json",
            "sound_vcs_request.json",
            "shared_perm_vcs_request.json",
        ):
            with self.subTest(name=name):
                report = run_request(EXAMPLES / name)
                payload = report_to_dict(report)
                text = json.dumps(payload, ensure_ascii=False)
                self.assertIn("rule", json.loads(text))

    def test_sound_example_accepted(self):
        report = run_request(EXAMPLES / "sound_vcs_request.json")
        self.assertTrue(report.accepted)
        self.assertTrue(report.security_ok)
        self.assertTrue(report.reconstruction_ok)

    def test_mandated_example_rejected_with_witness(self):
        request = load_request(EXAMPLES / "mandated_leak_request.json")
        self.assertEqual(len(request.comparisons), 1)
        report = run_request(request)
        self.assertFalse(report.accepted)
        witness = report.items[0].results["A"].witness
        self.assertEqual(witness.probability_x, Fraction(1, 2))
        self.assertEqual(witness.probability_y, Fraction(0, 1))

    def test_missing_and_bad_json(self):
        with self.assertRaises(RequestValidationError):
            load_request(ROOT / "examples" / "does_not_exist.json")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, dir=ROOT) as fh:
            fh.write("{not valid json")
            bad_path = fh.name
        try:
            with self.assertRaises(RequestValidationError):
                load_request(bad_path)
        finally:
            Path(bad_path).unlink(missing_ok=True)

    def test_index_reference_comparisons(self):
        data = {
            "rule": {
                "width": 1,
                "pixel_rules": [
                    {
                        "tables": {
                            "0": [{"weight": 1, "card_a": [1, 0], "card_b": [1, 0]}],
                            "1": [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
                        }
                    }
                ],
                "permutations": [[0, 1]],
                "permutation_weights": [1],
            },
            "patterns": ["0", "1"],
            "comparisons": [{"x_index": 0, "y_index": 1}],
            "offsets": [{"dx": 0, "dy": 0}],
            "threshold": 2,
        }
        request = request_from_dict(data)
        self.assertEqual(request.comparisons[0].x, (0,))
        self.assertEqual(request.comparisons[0].y, (1,))
        report = run_request(request)
        # Zero-offset overlay of the black candidate ORs to 11 (count 2),
        # white candidate ORs to 10 (count 1): threshold 2 reads back.
        self.assertTrue(report.reconstruction.ok)
        # But card A's pattern is identical for both colours in this rule,
        # so the single-custodian distribution is equal.
        self.assertTrue(report.items[0].results["A"].equal)


class TestCliMain(unittest.TestCase):
    def test_review_command_writes_json_and_exit_codes(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            out = Path(tmp) / "sound.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["review", str(EXAMPLES / "sound_vcs_request.json"),
                           "--out", str(out)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(payload["accepted"])

            out2 = Path(tmp) / "leak.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = main(["review", str(EXAMPLES / "mandated_leak_request.json"),
                            "--out", str(out2)])
            self.assertEqual(rc2, 2)  # rejection is a non-zero CLI status
            payload2 = json.loads(out2.read_text(encoding="utf-8"))
            self.assertFalse(payload2["accepted"])

    def test_demo_subprocess(self):
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, "-m", "card_reviewer", "demo"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("Scenario 1", proc.stdout)
        self.assertIn("不同", proc.stdout)
        self.assertIn("1/2", proc.stdout)
        self.assertIn("通过 (安全且可读回)", proc.stdout)

    def test_demo_json_flag_serialises(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["demo", "--json"])
        self.assertEqual(rc, 0)
        combined = json.loads(buf.getvalue())
        self.assertEqual(len(combined["scenarios"]), 3)
        self.assertIn("all_accepted", combined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
