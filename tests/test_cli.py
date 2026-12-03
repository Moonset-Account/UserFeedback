"""CLI tests: JSON contract, exit codes, --apply and malformed input."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

from regression_localizer.__main__ import main

DIAMOND = {
    "commits": {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": ["d"]},
    "rerunnable": ["a", "b", "c", "d", "e"],
    "observations": [["e", "fail"]],
}


def run_cli(payload, argv=None):
    stdin = io.StringIO(json.dumps(payload))
    stdout = io.StringIO()
    with mock.patch("sys.stdin", stdin), redirect_stdout(stdout):
        code = main(argv or [])
    return code, json.loads(stdout.getvalue())


class CliTests(unittest.TestCase):
    def test_planned_exit_code_and_payload(self):
        code, out = run_cli(DIAMOND)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "planned")
        self.assertEqual(out["next_probe"], "b")
        self.assertEqual(out["tied_probes"], ["b", "c", "d"])
        self.assertEqual(out["worst_case_runs"], 7.0)

    def test_identified_exit_code(self):
        payload = {
            "commits": {"c0": [], "c1": ["c0"], "c2": ["c1"]},
            "rerunnable": ["c0", "c1", "c2"],
            "observations": [["c0", "fail"], ["c2", "pass"]],
        }
        code, out = run_cli(payload)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "identified")
        self.assertEqual(out["candidates"], ["c0"])

    def test_inconsistent_exit_code(self):
        payload = {
            "commits": {"c0": [], "c1": ["c0"], "c2": ["c1"]},
            "rerunnable": ["c0", "c1", "c2"],
            "observations": [["c0", "fail"], ["c1", "pass"], ["c2", "pass"]],
        }
        code, out = run_cli(payload)
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "inconsistent")
        self.assertEqual(out["min_mismatches"], 2)

    def test_ambiguous_exit_code(self):
        payload = {
            "commits": {"c0": [], "c1": ["c0"], "c2": ["c1"]},
            "rerunnable": [],
            "observations": [],
        }
        code, out = run_cli(payload)
        self.assertEqual(code, 3)
        self.assertEqual(out["status"], "ambiguous")
        self.assertEqual(out["ambiguous_candidates"], ["c0", "c1", "c2"])

    def test_apply_appends_a_record(self):
        payload = dict(DIAMOND)
        code, out = run_cli(payload, ["--apply", "b", "pass"])
        self.assertEqual(code, 0)
        self.assertEqual(out["blame_counts"]["b"], 1)

    def test_observations_accept_a_mapping(self):
        payload = {
            "commits": {"a": [], "b": ["a"]},
            "rerunnable": ["a", "b"],
            "observations": {"b": "fail"},
        }
        code, out = run_cli(payload)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "planned")

    def test_malformed_input_returns_error(self):
        code, out = run_cli({"commits": {}})
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")

    def test_bad_apply_outcome_is_rejected(self):
        code, out = run_cli(DIAMOND, ["--apply", "b", "sideways"])
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")

    def test_input_file_is_read(self):
        import tempfile, os

        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        try:
            json.dump(DIAMOND, handle)
            handle.close()
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = main([handle.name])
            self.assertEqual(code, 0)
            out = json.loads(stdout.getvalue())
            self.assertEqual(out["next_probe"], "b")
        finally:
            os.unlink(handle.name)


if __name__ == "__main__":
    unittest.main()
