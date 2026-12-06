"""Golden small-domain table and the committed CSV/Markdown artifacts.

The hard-coded expected rows below were produced by the library and then
independently re-checked with the reference implementation and direct HMAC
vectors in ``test_feistel.py``.  This module also verifies that the artifacts
under ``examples/`` are not stale copies: every CSV row must equal what the
current code generates.
"""

import csv
import sys
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ROOT = _TESTS_DIR.parent
for _p in (str(_ROOT), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pseudonym_perm import (  # noqa: E402
    DEMO_KEY,
    DEMO_VERSION,
    build_mask_rows,
    build_table_rows,
    render_csv,
    render_markdown,
)

EXAMPLES = _ROOT / "examples"

# Locked forward/reverse table for range [100, 109], reserved {100,104,108},
# synthetic key DEMO_KEY, W=4/h=2, four HMAC-Feistel rounds + cycle walking.
GOLDEN_ROWS = [
    # original, rank, forward path, pseudo rank, pseudonym, reverse path, decoded
    (101, 0, (12, 1), 1, 102, (12, 0), 101),
    (102, 1, (10, 11, 4), 4, 106, (11, 10, 1), 102),
    (103, 2, (9, 0), 0, 101, (9, 2), 103),
    (105, 3, (6,), 6, 109, (3,), 105),
    (106, 4, (3,), 3, 105, (4,), 106),
    (107, 5, (13, 15, 2), 2, 103, (15, 13, 5), 107),
    (109, 6, (14, 5), 5, 107, (14, 6), 109),
]

GOLDEN_FORWARD_MAP = {row[0]: row[4] for row in GOLDEN_ROWS}


class GoldenTableTests(unittest.TestCase):
    def test_generated_rows_match_locked_golden_table(self):
        rows = build_table_rows()
        self.assertEqual(len(rows), len(GOLDEN_ROWS))
        for row, golden in zip(rows, GOLDEN_ROWS):
            self.assertEqual(
                (
                    row.original,
                    row.rank,
                    row.forward_path,
                    row.pseudonym_rank,
                    row.pseudonym,
                    row.reverse_path,
                    row.decoded,
                ),
                golden,
                msg=f"row mismatch for original={row.original}",
            )

    def test_golden_map_is_permutation_of_assignable_set(self):
        self.assertEqual(
            set(GOLDEN_FORWARD_MAP.values()),
            {101, 102, 103, 105, 106, 107, 109},
        )
        self.assertEqual(len(set(GOLDEN_FORWARD_MAP.values())), 7)
        self.assertTrue(all(p not in (100, 104, 108) for p in GOLDEN_FORWARD_MAP.values()))

    def test_mask_table_first_row_golden(self):
        masks = build_mask_rows()
        first = masks[0]
        self.assertEqual(
            (first["round"], first["right"], first["message_hex"]),
            (0, 0, "0000000000"),
        )
        self.assertEqual(
            first["hmac_sha256_hex"],
            "4ffc70b0f8342fcaf5b549e24ff9312923625109e2150568675032772603b76b",
        )
        self.assertEqual(first["mask"], 3)
        # 4 rounds * 2**h right halves = 16 mask rows.
        self.assertEqual(len(masks), 16)

    def test_render_csv_roundtrip_matches_rows(self):
        text = render_csv()
        reader = list(csv.reader(text.splitlines()))
        self.assertEqual(reader[0], [
            "original_license", "rank", "forward_feistel_outputs",
            "pseudonym_rank", "pseudonym_license",
            "reverse_feistel_outputs", "decoded_license",
        ])
        data_rows = reader[1:]
        self.assertEqual(len(data_rows), 7)
        for csv_row, golden in zip(data_rows, GOLDEN_ROWS):
            original, rank, fwd, prank, pseudo, rev, decoded = csv_row
            self.assertEqual(int(original), golden[0])
            self.assertEqual(int(rank), golden[1])
            self.assertEqual(tuple(map(int, fwd.split("->"))), golden[2])
            self.assertEqual(int(prank), golden[3])
            self.assertEqual(int(pseudo), golden[4])
            self.assertEqual(tuple(map(int, rev.split("->"))), golden[5])
            self.assertEqual(int(decoded), golden[6])

    def test_render_markdown_contains_every_golden_row_and_vector(self):
        md = render_markdown()
        self.assertIn(DEMO_VERSION, md)
        self.assertIn("| 101 | 0 | 12 → 1 | 1 | 102 | 12 → 0 | 101 |", md)
        self.assertIn("| 102 | 1 | 10 → 11 → 4 | 4 | 106 | 11 → 10 → 1 | 102 |", md)
        self.assertIn("4ffc70b0f8342fcaf5b549e24ff9312923625109e2150568675032772603b76b", md)
        self.assertIn("HMAC-SHA256", md)


class CommittedArtifactTests(unittest.TestCase):
    def test_csv_artifact_is_in_sync_with_code(self):
        csv_path = EXAMPLES / "small_domain_table.csv"
        self.assertTrue(csv_path.exists(), f"缺少表格产物 {csv_path}")
        with csv_path.open(encoding="utf-8", newline="") as handle:
            on_disk = list(csv.DictReader(handle))
        generated = list(csv.DictReader(render_csv().splitlines()))
        self.assertEqual(on_disk, generated)

    def test_markdown_artifact_exists_and_matches_render(self):
        md_path = EXAMPLES / "small_domain_table.md"
        self.assertTrue(md_path.exists(), f"缺少表格产物 {md_path}")
        self.assertEqual(md_path.read_text(encoding="utf-8"), render_markdown())


if __name__ == "__main__":
    unittest.main(verbosity=2)
