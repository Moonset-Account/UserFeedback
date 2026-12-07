"""Tests for the JSON command line interface."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from seal_ruler.cli import main, demo_payload


class TestCliDemo(unittest.TestCase):
    def test_demo_payload_covers_all_categories(self):
        payload = demo_payload()
        self.assertTrue(payload["demo"])
        by_case = {r["case"]: r for r in payload["results"]}
        self.assertEqual(
            by_case["within-limit"]["status"], "within_limit"
        )
        self.assertEqual(
            by_case["possible-exceed"]["status"], "possible_exceed"
        )
        self.assertEqual(
            by_case["certain-exceed"]["status"], "exceeds"
        )
        self.assertEqual(
            by_case["incompatible"]["status"], "incompatible"
        )

    def test_demo_command_prints_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(len(data["results"]), 4)


class TestCliEvaluate(unittest.TestCase):
    SPEC = {
        "name": "cli-test",
        "pixels": [0.0, 10.0, 20.0],
        "cell_intervals": [[9.0, 11.0], [19.0, 21.0]],
        "ratio_change_limit": 1.0,
        "change_mode": "absolute",
        "endpoints": [2.0, 18.0],
        "permitted_opening": 20.0,
    }

    def test_evaluate_from_spec_file(self):
        with tempfile.TemporaryDirectory() as td:
            spec_path = Path(td) / "spec.json"
            spec_path.write_text(json.dumps(self.SPEC), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["evaluate", "--spec", str(spec_path)])
            self.assertEqual(rc, 0)
            result = json.loads(buf.getvalue())
            self.assertIn(result["status"], {
                "within_limit", "possible_exceed", "exceeds", "incompatible"
            })
            self.assertEqual(result["calibration_name"], "cli-test")
            self.assertIsNotNone(result["distance_bounds"])

    def test_evaluate_inline_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([
                "evaluate",
                "--json-string",
                json.dumps({
                    "ticks": [[0, 0, 0], [10, 9, 11]],
                    "endpoints": [0, 10],
                    "permitted_opening": 15,
                }),
            ])
        self.assertEqual(rc, 0)
        result = json.loads(buf.getvalue())
        self.assertEqual(result["status"], "within_limit")

    def test_missing_spec_file_returns_error_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["evaluate", "--spec", "/nonexistent/spec.json"])
        self.assertEqual(rc, 2)
        result = json.loads(buf.getvalue())
        self.assertEqual(result["status"], "error")

    def test_invalid_spec_returns_error_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            # Well-formed required fields but no calibration data source.
            rc = main(["evaluate", "--json-string", json.dumps(
                {"endpoints": [0, 1], "permitted_opening": 5}
            )])
        self.assertEqual(rc, 2)
        result = json.loads(buf.getvalue())
        self.assertEqual(result["status"], "error")

    def test_missing_required_field_returns_error_json(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["evaluate", "--json-string", json.dumps({"endpoints": [0, 1]})])
        self.assertEqual(rc, 2)
        result = json.loads(buf.getvalue())
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
