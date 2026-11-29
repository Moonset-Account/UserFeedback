"""Command-line and JSON example coverage."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr

from helpers import PAGE, config, owner, share, win

import isolation_check as ic
from isolation_check.__main__ import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(ROOT, "examples", "platform_conflict.json")


class ExampleConfigTests(unittest.TestCase):
    def test_example_file_loads_and_reports_conflicts(self):
        cfg = ic.PlatformConfig.from_json_file(EXAMPLE)
        report = ic.check_platform(cfg)
        self.assertFalse(report.is_isolated)
        self.assertEqual(report.page_count, 3)
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", report.codes())
        self.assertIn("PAGE_FOREIGN_WRITE", report.codes())
        # display shares page 0 read-only with gpu, so it is not excess.
        self.assertEqual(report.page(0).excess_flags, "-")

    def test_example_revocation_clears_isp_conflicts(self):
        cfg = ic.PlatformConfig.from_json_file(EXAMPLE)
        result = ic.revoke_window(cfg, "isp")
        self.assertTrue(result.after.is_isolated)
        self.assertEqual(result.fully_unmapped_pages, (2,))
        # Page 1 is still mapped by gpu, so it is not unmapped.
        self.assertNotIn(1, result.fully_unmapped_pages)


class CliTests(unittest.TestCase):
    def test_cli_text_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([EXAMPLE])
        self.assertEqual(code, 1)  # conflicts present
        text = out.getvalue()
        self.assertIn("isolated=False", text)
        self.assertIn("WINDOW_EDGE_INTO_FOREIGN_PAGE", text)

    def test_cli_json_output_is_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([EXAMPLE, "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["page_size"], PAGE)
        self.assertEqual(payload["summary"]["pages"], 3)

    def test_cli_revoke_reports_clean_after(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([EXAMPLE, "--revoke", "isp"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("== revocation ==", text)
        self.assertIn("page 2:", text)

    def test_cli_revoke_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([EXAMPLE, "--revoke", "isp", "--pages", "2", "--json"])
        # Revoking only page 2 leaves isp's page-1 conflict, so exit is 1.
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["window"], "isp")
        self.assertEqual(payload["revoked_pages"], [2])
        self.assertEqual(
            [c["index"] for c in payload["page_changes"]], [2]
        )
        self.assertEqual(payload["page_changes"][0]["after_effective_flags"], "-")

    def test_cli_missing_file(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = main([os.path.join(ROOT, "examples", "does-not-exist.json")])
        self.assertEqual(code, 2)
        self.assertIn("error:", err.getvalue())

    def test_module_entry_point_runs(self):
        result = subprocess.run(
            [sys.executable, "-m", "isolation_check", EXAMPLE],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("isolated=False", result.stdout)

    def test_clean_config_exits_zero(self):
        handle_path = os.path.join(ROOT, "tests", "_tmp_clean.json")
        cfg = config(
            win("gpu", "gpu", 0, PAGE, write=True),
            owners=(owner(0, 1, "gpu"),),
        )
        try:
            with open(handle_path, "w", encoding="utf-8") as handle:
                json.dump(cfg.to_dict(), handle)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main([handle_path])
            self.assertEqual(code, 0)
            self.assertIn("isolated=True", out.getvalue())
        finally:
            if os.path.exists(handle_path):
                os.unlink(handle_path)


if __name__ == "__main__":
    unittest.main()
