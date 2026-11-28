"""End-to-end reopen test: a fresh interpreter queries only the stored index.

The original payloads live in a temporary directory that the child process is
never told about; it receives the index file path and the query only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from logindex import RecordLocation, ShardIndex

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHILD = textwrap.dedent(
    """
    import json, sys
    sys.path.insert(0, sys.argv[1])
    from logindex import ShardIndex

    index = ShardIndex.load(sys.argv[2])
    pattern = bytes.fromhex(sys.argv[3])
    print(json.dumps({
        "records": index.record_count,
        "count": index.count(pattern),
        "hits": [[h.record, h.offset] for h in index.grep(pattern)],
        "steps": [h.lf_steps for h in index.locate(pattern)],
        "interval": index.sampling_interval,
        "location": [index.to_record_location(index.to_payload_position(1, 2)).record,
                     index.to_record_location(index.to_payload_position(1, 2)).offset],
    }))
    """
)


class ReopenProcessTests(unittest.TestCase):
    def test_child_process_queries_index_only(self) -> None:
        payloads = [b"filler", b"xxKEYyy", b"KEY", b"nothing here"]
        index = ShardIndex.build(payloads, sampling_interval=4)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "archive.idx")
            index.save(path)
            result = subprocess.run(
                [sys.executable, "-I", "-c", CHILD, WORKSPACE, path, b"KEY".hex()],
                capture_output=True,
                text=True,
                cwd=tmp,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["records"], 4)
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["hits"], [[1, 2], [2, 0]])
        self.assertEqual(data["interval"], 4)
        self.assertTrue(all(step <= data["interval"] - 1 for step in data["steps"]))
        self.assertEqual(data["location"], [1, 2])

    def test_index_file_is_plain_json(self) -> None:
        index = ShardIndex.build([b"abc"], sampling_interval=2)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.idx")
            index.save(path)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        self.assertEqual(data["format"], "logindex-fm")
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["record_count"], 1)
        self.assertEqual(data["total_length"], 3)
        self.assertNotIn("payload", data)

    def test_grep_reports_each_occurrence_once(self) -> None:
        # Overlapping occurrences of "aa" in one record must all be reported.
        payloads = [b"aaaa"]
        index = ShardIndex.build(payloads, sampling_interval=2)
        hits = index.grep(b"aa")
        self.assertEqual(hits, [RecordLocation(0, 0), RecordLocation(0, 1), RecordLocation(0, 2)])
        self.assertEqual(len({(h.record, h.offset) for h in hits}), 3)
        self.assertEqual(index.count(b"aa"), 3)


if __name__ == "__main__":
    unittest.main()
