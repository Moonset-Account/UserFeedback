import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from config_preflight.cli import main

ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def test_cli_prints_approved_json_for_normal_example(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = main(["--spec", str(ROOT / "examples" / "normal_release.json")])
        self.assertEqual(exit_code, 0)
        report = json.loads(output.getvalue())
        self.assertTrue(report["approved"])
        self.assertEqual(report["combination_status_counts"], {"unique": 2, "infeasible": 0, "multiple": 0})

    def test_cli_writes_report_file_and_returns_blocked_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            spec_path = Path(directory) / "spec.json"
            output_path = Path(directory) / "report.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "version": "cli-blocked",
                        "parameters": {"x": "count"},
                        "equations": [
                            {"id": "x-one", "target": "x", "offset": 1},
                            {"id": "x-two", "target": "x", "offset": 2},
                        ],
                        "services": {"reader": {"reads": {"x": "count"}}},
                    }
                ),
                encoding="utf-8",
            )
            exit_code = main(["--spec", str(spec_path), "--output", str(output_path)])
            self.assertEqual(exit_code, 3)
            report = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertFalse(report["approved"])
            self.assertEqual(report["combinations"][0]["status"], "infeasible")
            self.assertEqual(
                {core["id"] for core in report["combinations"][0]["unsat_core"]},
                {"x-one", "x-two"},
            )

    def test_module_entry_point_runs(self):
        result = subprocess.run(
            [sys.executable, "-m", "config_preflight", "--spec", str(ROOT / "examples" / "internal_sum.json")],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["approved"])
        self.assertEqual(report["combinations"][0]["parameter_status"]["public_sum"], "unique")


if __name__ == "__main__":
    unittest.main()
