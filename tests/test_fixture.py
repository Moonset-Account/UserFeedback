"""Fixture parsing tests (JSON and text forms)."""

import json
import tempfile
import unittest
from pathlib import Path

from tape_merge import load, load_json, load_text
from tape_merge.fixture import from_mapping


class JsonFixtureTests(unittest.TestCase):
    def test_json_roundtrip(self):
        data = {
            "tapes": 4,
            "read_only": [2],
            "runs": [
                {"tape": 0, "size": 12,
                 "records": [[1, 1], [4, 2], [7, 3]]},
                {"tape": 1, "records": [[2, 4], [5, 5]]},
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "case.json"
            path.write_text(json.dumps(data))
            fixture = load_json(path)
        self.assertEqual(fixture.tape_count, 4)
        self.assertEqual(fixture.read_only, (2,))
        self.assertEqual(len(fixture.segments), 2)
        self.assertEqual(fixture.segments[0].size, 12)
        # Size defaults to record count.
        self.assertEqual(fixture.segments[1].size, 2)
        self.assertEqual(fixture.total_bytes, 14)

    def test_explicit_position_and_uid(self):
        fixture = from_mapping({
            "tapes": 2,
            "runs": [
                {"tape": 0, "position": 1, "uid": "custom",
                 "records": [[1, 1]]},
                {"tape": 0, "position": 0, "records": [[2, 2]]},
            ],
        })
        by_pos = {s.position: s for s in fixture.segments}
        self.assertEqual(by_pos[1].uid, "custom")
        self.assertEqual(by_pos[1].records[0].seq, 1)

    def test_missing_tapes_rejected(self):
        with self.assertRaises(ValueError):
            from_mapping({"runs": [{"tape": 0, "records": [[1, 1]]}]})

    def test_empty_runs_rejected(self):
        with self.assertRaises(ValueError):
            from_mapping({"tapes": 2, "runs": []})

    def test_bad_record_shape_rejected(self):
        with self.assertRaises(ValueError):
            from_mapping({"tapes": 2,
                          "runs": [{"tape": 0, "records": [[1]]}]})


class TextFixtureTests(unittest.TestCase):
    def test_header_and_records(self):
        text = "\n".join([
            "tapes 4 read_only 2,3",
            "0 12 1:1,4:2,7:3",
            "1 8 2:4,5:5",
        ])
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "case.txt"
            path.write_text(text)
            fixture = load_text(path)
        self.assertEqual(fixture.tape_count, 4)
        self.assertEqual(fixture.read_only, (2, 3))
        self.assertEqual([s.size for s in fixture.segments], [12, 8])
        self.assertEqual([r.seq for r in fixture.segments[0].records], [1, 2, 3])

    def test_size_optional(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "case.txt"
            path.write_text("0 1:1,4:2\n")
            fixture = load_text(path)
        self.assertEqual(fixture.segments[0].size, 2)

    def test_comments_and_blank_lines_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "case.txt"
            path.write_text("# comment\n\n0 3:1\n\n")
            fixture = load_text(path)
        self.assertEqual(len(fixture.segments), 1)

    def test_dispatch_on_suffix(self):
        with tempfile.TemporaryDirectory() as td:
            json_path = Path(td) / "a.json"
            json_path.write_text(json.dumps({
                "tapes": 2,
                "runs": [{"tape": 0, "records": [[1, 1]]}],
            }))
            txt_path = Path(td) / "a.txt"
            txt_path.write_text("0 1:1\n")
            self.assertEqual(len(load(json_path).segments), 1)
            self.assertEqual(len(load(txt_path).segments), 1)

    def test_bad_token_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.txt"
            path.write_text("0 3\n")
            with self.assertRaises(ValueError):
                load_text(path)


if __name__ == "__main__":
    unittest.main()
