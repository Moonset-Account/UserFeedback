import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from keepalive_merge import MergeInputError  # noqa: E402
from keepalive_merge.cli import run  # noqa: E402


def _request():
    return {
        "interval": [100, 106],
        "groups": [
            {
                "name": "probe-A",
                "boot_generations": [{"boot_epoch": 1, "epoch_base": 100}],
                "links": [
                    {
                        "link_id": "line-A",
                        "packets": [
                            {"period_seq": 0, "t_mono": 0.0},
                            {"period_seq": 1, "t_mono": 1.0},
                            {"period_seq": 4, "t_mono": 4.0},
                            {"period_seq": 5, "t_mono": 5.0},
                        ],
                        "live_from": 100,
                        "live_until": 105,
                        "completeness": "complete",
                    },
                    {
                        "link_id": "line-B",
                        "packets": [
                            {"period_seq": 0, "t_mono": 0.5},
                            {"period_seq": 1, "t_mono": 1.5},
                        ],
                        "live_from": 100,
                        "live_until": 105,
                        "completeness": "truncated",
                    },
                ],
            }
        ],
    }


class CliTests(unittest.TestCase):
    def test_run_returns_report(self):
        report = run(_request())
        self.assertEqual(report["interval"], {"start": 100, "end": 106})
        group = report["groups"][0]
        self.assertEqual(group["stats"]["expected"], 6)
        self.assertEqual(group["stats"]["received"], 4)
        self.assertEqual(group["stats"]["pending"], 2)  # line-B is truncated

    def test_missing_interval(self):
        request = {"groups": []}
        with self.assertRaises(MergeInputError):
            run(request)

    def test_end_to_end_subprocess(self):
        request = _request()
        with tempfile.TemporaryDirectory() as tmp:
            request_path = os.path.join(tmp, "request.json")
            output_path = os.path.join(tmp, "report.json")
            with open(request_path, "w", encoding="utf-8") as handle:
                json.dump(request, handle)
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "keepalive_merge",
                    request_path,
                    "-o",
                    output_path,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            with open(output_path, "r", encoding="utf-8") as handle:
                report = json.load(handle)
        self.assertEqual(report["groups"][0]["name"], "probe-A")
        self.assertEqual(report["totals"]["expected"], 6)

    def test_end_to_end_error_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            request_path = os.path.join(tmp, "request.json")
            with open(request_path, "w", encoding="utf-8") as handle:
                json.dump({"groups": [], "interval": [5, 4]}, handle)
            completed = subprocess.run(
                [sys.executable, "-m", "keepalive_merge", request_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("error:", completed.stderr)


if __name__ == "__main__":
    unittest.main()
