import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from regression_orchestrator.cli import main
from regression_orchestrator.fixtures import residual_trap_payload


class CliTests(unittest.TestCase):
    def test_cli_summary_and_full_report(self):
        payload = residual_trap_payload()
        with tempfile.TemporaryDirectory() as directory:
            payload_path = Path(directory) / "workbench.json"
            payload_path.write_text(json.dumps(payload), encoding="utf-8")

            summary = io.StringIO()
            with contextlib.redirect_stdout(summary):
                return_code = main([str(payload_path)])
            summary_text = summary.getvalue()

            full = io.StringIO()
            with contextlib.redirect_stdout(full):
                full_return = main(["--full", str(payload_path)])
            full_report = json.loads(full.getvalue())

        self.assertEqual(return_code, 0)
        self.assertEqual(full_return, 0)
        self.assertIn("optimal total duration: 6", summary_text)
        self.assertIn("iso-reconnect", summary_text)
        self.assertTrue(full_report["feasible"])
        self.assertEqual(full_report["total_duration"], 6)

    def test_cli_missing_file_returns_error_code(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            return_code = main(["/nonexistent/path/workbench.json"])
        self.assertEqual(return_code, 2)
        self.assertIn("error:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
