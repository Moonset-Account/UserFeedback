"""Subprocess and in-process tests for the command line interface."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from replay_invites.cli import main

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic_case.json"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
    return subprocess.run(
        [sys.executable, "-m", "replay_invites", "--data", str(DATA), *args],
        cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=60,
    )


class CliTests(unittest.TestCase):
    def test_day_report_contains_headline_explanation(self):
        proc = run_cli("day", "--date", "2026-10-19",
                       "--at", "2026-10-19T12:00:00Z", "--display-tz", "TZ/East")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("2026-10-19", out)
        self.assertIn("MAIL-2001", out)          # displayed B1 row
        self.assertIn("MAIL-1003", out)          # effective reschedule for A3
        self.assertIn("MAIL-1004", out)          # late stale withdrawal
        self.assertIn("旧序号被压制", out)
        self.assertIn("没有改变当日视图", out)

    def test_day_json_is_machine_readable(self):
        proc = run_cli("day", "--date", "2026-10-20",
                       "--at", "2026-10-20T12:00:00Z", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["query_date"], "2026-10-20")
        self.assertEqual(len(payload["sessions"]), 2)
        a3 = next(s for s in payload["sessions"] if "2026-10-19T10:00:00" in s["identity"])
        self.assertEqual(a3["status"], "scheduled")
        self.assertEqual(a3["mail_id"], "MAIL-1003")
        self.assertEqual(a3["display_time"], "2026-10-20T14:00:00")

    def test_seals_command_lists_transitions(self):
        proc = run_cli("seals")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("SEAL-1", proc.stdout)
        self.assertIn("SEAL-2", proc.stdout)
        self.assertIn("SEAL-3", proc.stdout)
        self.assertIn("MAIL-1004=旧序号被压制", proc.stdout.replace(" ", ""))
        self.assertIn("同序号异文-歧义", proc.stdout)

    def test_why_command_for_stale_withdrawal(self):
        proc = run_cli("why", "--mail", "MAIL-1004",
                       "--at", "2026-10-19T12:00:00Z")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("MAIL-1004", proc.stdout)
        self.assertIn("MAIL-1003", proc.stdout)
        self.assertIn("旧序号被压制", proc.stdout)
        self.assertIn("序号 1", proc.stdout)

    def test_why_unknown_mail_returns_error_code(self):
        rc = main(["--data", str(DATA), "why", "--mail", "NOPE"])
        self.assertEqual(rc, 2)

    def test_missing_data_file_returns_error_code(self):
        rc = main(["--data", str(ROOT / "does-not-exist.json"),
                   "day", "--date", "2026-10-20"])
        self.assertEqual(rc, 2)

    def test_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, "-m", "replay_invites", "--help"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("day", proc.stdout)
        self.assertIn("seals", proc.stdout)


if __name__ == "__main__":
    unittest.main()
