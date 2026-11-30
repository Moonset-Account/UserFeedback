"""Tests for the command-line entrypoint."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from labelreplay.__main__ import main

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, "..", "examples", "swap_scenario.json")
SWAP = os.path.join(HERE, "..", "examples", "subtree_swap.json")


class CliTests(unittest.TestCase):
    def _write(self, text):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_success_prints_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main([EXAMPLE])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["final_labels"]["f1"], "public")
        self.assertEqual(payload["violations"][0]["file_id"], "f2")

    def test_strict_returns_three(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main([EXAMPLE, "--strict"])
        self.assertEqual(rc, 3)
        self.assertIn("f2", err.getvalue())

    def test_missing_file_returns_two(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main([os.path.join(HERE, "does-not-exist.json")])
        self.assertEqual(rc, 2)
        self.assertIn("cannot read", err.getvalue())

    def test_invalid_json_returns_two(self):
        path = self._write("{not json")
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main([path])
        self.assertEqual(rc, 2)
        self.assertIn("not valid JSON", err.getvalue())

    def test_structural_error_returns_two(self):
        path = self._write(json.dumps({"labels": ["public"]}))  # missing root
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main([path])
        self.assertEqual(rc, 2)
        self.assertIn("error:", err.getvalue())

    def test_swap_example_reports_review(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main([SWAP])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertIn("c1", payload["review_commits"])
        self.assertTrue(payload["commits"][0]["path_rebindings"])


if __name__ == "__main__":
    unittest.main()
