"""CLI and end-to-end tests over bundled example files."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(ROOT, "examples")


def run_cli(path):
    return subprocess.run(
        [sys.executable, "-m", "plugin_guard", path],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


class CliTests(unittest.TestCase):
    def test_accept_example(self):
        result = run_cli(os.path.join(EXAMPLES, "accepted_loop.json"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("accepted", result.stdout)

    def test_reject_example(self):
        result = run_cli(os.path.join(EXAMPLES, "rejected_borrow_move.json"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("rejected at path", result.stdout)
        self.assertIn("move-forbidden-while-borrowed", result.stdout)

    def test_malformed_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"entry": 0, "slot_count": 0, "instructions": []}, handle)
            result = run_cli(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("malformed program", result.stderr)

    def test_stdin_input(self):
        doc = {
            "entry": 0,
            "slot_count": 1,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 5, "slot": 0, "next": [1]},
                {"id": 1, "op": "destroy", "handle": 5, "next": [2]},
                {"id": 2, "op": "exit"},
            ],
        }
        proc = subprocess.run(
            [sys.executable, "-m", "plugin_guard", "-"],
            cwd=ROOT,
            input=json.dumps(doc),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("accepted", proc.stdout)

    def test_max_states_fails_closed(self):
        doc = {
            "entry": 0,
            "slot_count": 2,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "jump", "next": [2]},
                {"id": 2, "op": "exit"},
            ],
        }
        proc = subprocess.run(
            [sys.executable, "-m", "plugin_guard", "-", "--max-states", "2"],
            cwd=ROOT,
            input=json.dumps(doc),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("refusing to accept", proc.stderr)


class ExampleFileTests(unittest.TestCase):
    def test_examples_present(self):
        for name in ("accepted_loop.json", "accepted_cleanup.json",
                     "rejected_borrow_move.json", "rejected_double_owner.json"):
            self.assertTrue(os.path.exists(os.path.join(EXAMPLES, name)), name)


if __name__ == "__main__":
    unittest.main()
