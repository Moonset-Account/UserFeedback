"""End-to-end CLI behaviour over the shipped example."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from _helpers import WORKSPACE

from thumbaudit.__main__ import main

EXAMPLE = WORKSPACE / "examples" / "shared_desk_logout.json"


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_run_reports_leak_and_exits_one(self):
        code, out, _ = _run(["run", str(EXAMPLE)])
        self.assertEqual(code, 1)
        self.assertIn("== leaks", out)
        self.assertIn("recent_files/notes", out)
        self.assertIn("first_tick=8", out)

    def test_run_json_is_parseable(self):
        code, out, _ = _run(["run", str(EXAMPLE), "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["scenario"], "shared-desk-logout")
        self.assertEqual(len(payload["leaks"]), 1)

    def test_verify_fails_on_shipped_leak_by_default(self):
        code, _, err = _run(["verify", str(EXAMPLE)])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", err)
        self.assertIn("cross_session_leak", err)

    def test_verify_with_expect_leaks_checks_other_expectations(self):
        code, out, err = _run(["verify", str(EXAMPLE), "--expect-leaks"])
        self.assertEqual(code, 0, err)
        self.assertIn("PASS", out)

    def test_bad_scenario_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{oops", encoding="utf-8")
            code, _, err = _run(["run", str(path)])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)


if __name__ == "__main__":
    unittest.main()
