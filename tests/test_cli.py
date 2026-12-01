"""CLI tests for plan/replay/verify."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tape_merge.cli import main

FIXTURE = {
    "tapes": 4,
    "read_only": [],
    "runs": [
        {"tape": 0, "size": 12, "records": [[1, 1], [4, 2], [7, 3]]},
        {"tape": 1, "size": 12, "records": [[2, 4], [5, 5], [8, 6]]},
        {"tape": 2, "size": 8, "records": [[3, 7], [6, 8]]},
    ],
}

NO_EMPTY = {
    "tapes": 4,
    "runs": [
        {"tape": 0, "records": [[1, 1]]},
        {"tape": 1, "records": [[2, 2]]},
        {"tape": 2, "records": [[3, 3]]},
        {"tape": 3, "records": [[4, 4]]},
    ],
}


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def _write(self, td, data, name="case.json"):
        path = Path(td) / name
        path.write_text(json.dumps(data))
        return str(path)

    def test_plan_text_output(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, FIXTURE)
            code, out, _err = run_main(["plan", path])
        self.assertEqual(code, 0)
        self.assertIn("result: ok", out)
        self.assertIn("copy_bytes: 32", out)
        self.assertIn("result_order (seq): [1, 4, 7, 2, 5, 8, 3, 6]", out)

    def test_plan_json_output(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, FIXTURE)
            code, out, _err = run_main(["plan", path, "--json"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["copy_bytes"], 32)
        self.assertEqual(payload["load_count"], 1)
        self.assertEqual(len(payload["final_catalog"]), 1)

    def test_plan_infeasible_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, NO_EMPTY)
            code, out, _err = run_main(["plan", path])
        self.assertEqual(code, 2)
        self.assertIn("no_empty_tape", out)

    def test_verify_reports_optimum(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, FIXTURE)
            code, out, _err = run_main(["verify", path])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(payload["plan_valid"])
        self.assertTrue(payload["optimal"])
        self.assertEqual(payload["plan_cost"], payload["brute_force_best"])

    def test_verify_infeasible_consistent(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, NO_EMPTY)
            code, out, _err = run_main(["verify", path])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertIsNone(payload["brute_force_best"])
        self.assertTrue(payload["consistent"])

    def test_replay_clean(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, FIXTURE)
            out_dir = Path(td) / "out"
            code, out, _err = run_main(
                ["replay", path, "--out", str(out_dir)])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(payload["matches_plan"])
        self.assertEqual(payload["duplicate_seqs"], [])

    def test_replay_with_crash(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, FIXTURE)
            out_dir = Path(td) / "out"
            code, out, _err = run_main(
                ["replay", path, "--out", str(out_dir), "--crash-at-write", "2"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(payload["matches_plan"])
        self.assertEqual(payload["duplicate_seqs"], [])
        self.assertTrue(any("crashed" in e for e in payload["episodes"]))

    def test_replay_infeasible_refused(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, NO_EMPTY)
            code, out, err = run_main(
                ["replay", path, "--out", str(Path(td) / "out")])
        self.assertEqual(code, 2)
        self.assertIn("infeasible", err)


if __name__ == "__main__":
    unittest.main()
