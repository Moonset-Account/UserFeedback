import json
import os
import subprocess
import sys
import tempfile
import unittest
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def run_cli(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-m", "stackplan", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        input=stdin,
    )


class CliTests(unittest.TestCase):
    def test_example_within_budget(self):
        result = run_cli(
            "--program", str(EXAMPLES / "program.json"),
            "--trace", str(EXAMPLES / "interleaved.txt"),
            "--budget", "8000",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("peak: 7800 bytes", result.stdout)
        self.assertIn("fits", result.stdout)

    def test_example_over_budget(self):
        result = run_cli(
            "--program", str(EXAMPLES / "program.json"),
            "--trace", str(EXAMPLES / "interleaved.txt"),
            "--budget", "6000",
        )
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("first excess at event #9", result.stdout)

    def test_json_output_reports_first_excess(self):
        result = run_cli(
            "--program", str(EXAMPLES / "program.json"),
            "--trace", str(EXAMPLES / "interleaved.txt"),
            "--budget", "6000", "--json",
        )
        self.assertEqual(result.returncode, 3, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["peak_bytes"], 7800)
        self.assertEqual(data["first_excess"]["seq"], 9)
        self.assertEqual(data["first_excess"]["event"], "enter work")
        self.assertEqual(data["peak_per_task"], {"A": 3900, "B": 3900})

    def test_stdin_trace(self):
        trace = (EXAMPLES / "interleaved.txt").read_text(encoding="utf-8")
        result = run_cli(
            "--program", str(EXAMPLES / "program.json"),
            "--trace", "-",
            stdin=trace,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("peak: 7800 bytes", result.stdout)

    def test_rejected_trace(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
            handle.write("run A\n")
            bad = handle.name
        try:
            result = run_cli(
                "--program", str(EXAMPLES / "program.json"), "--trace", bad
            )
        finally:
            os.unlink(bad)
        self.assertEqual(result.returncode, 1)
        self.assertIn("never spawned", result.stderr)

    def test_missing_program(self):
        result = run_cli(
            "--program", str(EXAMPLES / "absent.json"),
            "--trace", str(EXAMPLES / "interleaved.txt"),
        )
        self.assertEqual(result.returncode, 2)

    def test_missing_trace(self):
        result = run_cli(
            "--program", str(EXAMPLES / "program.json"),
            "--trace", str(EXAMPLES / "absent.txt"),
        )
        self.assertEqual(result.returncode, 2)

    def test_malformed_program_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write("{not json")
            bad = handle.name
        try:
            result = run_cli(
                "--program", bad, "--trace", str(EXAMPLES / "interleaved.txt")
            )
        finally:
            os.unlink(bad)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
