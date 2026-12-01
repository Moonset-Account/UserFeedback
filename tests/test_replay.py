"""Tests for the replay driver and command-line interface."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from jobctl import SpecError, replay, replay_document
from jobctl.replay import load_document, main

SCENARIO = {
    "session": {
        "session": 42,
        "terminal": {"foreground": 10},
        "groups": [{"gid": 10}, {"gid": 20}],
        "processes": [
            {"pid": 10, "group": 10, "parent": 1},
            {"pid": 20, "group": 20, "parent": 10},
        ],
    },
    "events": [
        {"type": "input", "data": "hello"},
        {"type": "read", "pid": 20, "count": 2},
        {"type": "foreground", "gid": 20},
        {"type": "continue", "gid": 20},
        {"type": "read", "pid": 20, "count": 2},
    ],
}


class ReplayTests(unittest.TestCase):
    def test_replay_from_mapping(self):
        observations = replay(SCENARIO)
        self.assertEqual([o["event"] for o in observations], [1, 2, 3, 4, 5])
        self.assertEqual(observations[4]["detail"]["consumed"], "he")
        self.assertEqual(observations[4]["terminal"]["unconsumed_input"], "llo")

    def test_replay_from_json_text(self):
        observations = replay(json.dumps(SCENARIO))
        self.assertEqual(len(observations), 5)
        self.assertEqual(observations[2]["foreground_group"], 20)

    def test_replay_document_rejects_unknown_top_level_key(self):
        document = dict(SCENARIO)
        document["bogus"] = 1
        with self.assertRaises(SpecError):
            replay_document(document)

    def test_replay_requires_session_and_events(self):
        with self.assertRaises(SpecError):
            replay_document({"events": []})
        with self.assertRaises(SpecError):
            replay_document({"session": {}})

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaises(SpecError):
            load_document('{"session": {}, "session": {}}')

    def test_invalid_json_rejected(self):
        with self.assertRaises(SpecError):
            load_document("{not json")

    def test_duplicate_ids_in_spec_rejected(self):
        document = json.loads(json.dumps(SCENARIO))
        document["session"]["processes"].append({"pid": 10, "group": 10})
        with self.assertRaises(SpecError):
            replay_document(document)


class CommandLineTests(unittest.TestCase):
    def test_main_reads_a_file_and_prints_one_json_object_per_line(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(SCENARIO, handle)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = main([path])
            self.assertEqual(code, 0)
            lines = stdout.getvalue().splitlines()
            self.assertEqual(len(lines), 5)
            payload = [json.loads(line) for line in lines]
            self.assertEqual(payload[-1]["terminal"]["unconsumed_input"], "llo")
        finally:
            os.unlink(path)

    def test_main_reads_stdin_when_path_is_dash(self):
        # main() consults sys.stdin; substitute a StringIO for the test.
        import sys
        original = sys.stdin
        sys.stdin = io.StringIO(json.dumps(SCENARIO))
        try:
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = main(["-"])
        finally:
            sys.stdin = original
        self.assertEqual(code, 0)
        self.assertEqual(len(stdout.getvalue().splitlines()), 5)

    def test_main_reports_errors_on_stderr(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(
                    '{"session": {"groups": []}, '
                    '"events": [{"type": "nope"}]}')
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = main([path])
            self.assertEqual(code, 2)
            self.assertIn("unknown event type", stderr.getvalue())
        finally:
            os.unlink(path)

    def test_main_reports_missing_file(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
            code = main(["/nonexistent/scenario.json"])
        self.assertEqual(code, 2)
        self.assertIn("jobctl:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
