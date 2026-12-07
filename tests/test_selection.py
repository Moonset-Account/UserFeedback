import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitplane import (  # noqa: E402
    ALL,
    ANY,
    Predicate,
    Range,
    BitPlaneTable,
    WORD_BITS,
)
from tests._helpers import random_rows, ref_select, register_widths  # noqa: E402


SCHEMA = [("a", 16), ("b", 32)]
register_widths(SCHEMA)


def build(n=200, seed=7):
    rows = random_rows(n, SCHEMA, seed=seed, null_column="a", null_every=11)
    t = BitPlaneTable(SCHEMA)
    t.append(rows)
    return t, rows


def selected_indices(masks):
    out = []
    for block, mask in enumerate(masks):
        while mask:
            low = mask & -mask
            lane = low.bit_length() - 1
            out.append(block * WORD_BITS + lane)
            mask ^= low
    return out


class TestSelection(unittest.TestCase):
    def test_single_range_matches_reference(self):
        t, rows = build()
        pred = Predicate([Range("a", low=-100, high=500)])
        masks, stats = t.selection(pred)
        self.assertEqual(selected_indices(masks), ref_select(rows, pred))
        self.assertEqual(stats.rows_selected, len(ref_select(rows, pred)))

    def test_unbounded_sides_and_negative_bounds(self):
        t, rows = build()
        for pred in (
            Predicate([Range("a", low=-5)]),
            Predicate([Range("a", high=-5)]),
            Predicate([Range("b", low=-1_000_000, high=1_000_000)]),
        ):
            masks, _ = t.selection(pred)
            self.assertEqual(selected_indices(masks), ref_select(rows, pred))

    def test_nulls_never_match(self):
        t, rows = build()
        pred = Predicate([Range("a")])  # whole domain
        masks, _ = t.selection(pred)
        picked = set(selected_indices(masks))
        for i, row in enumerate(rows):
            if row["a"] is None:
                self.assertNotIn(i, picked)

    def test_compound_all_and_any(self):
        t, rows = build()
        pred_all = Predicate(
            [Range("a", low=-50, high=50), Range("b", low=-100, high=100)], ALL
        )
        pred_any = Predicate(
            [Range("a", low=1000), Range("b", high=-1000)], ANY
        )
        for pred in (pred_all, pred_any):
            masks, _ = t.selection(pred)
            self.assertEqual(selected_indices(masks), ref_select(rows, pred))

    def test_overlapping_terms_select_each_row_once(self):
        t, rows = build()
        pred = Predicate(
            [Range("a", low=-1000, high=0), Range("a", low=-1, high=1000)], ANY
        )
        masks, stats = t.selection(pred)
        idx = selected_indices(masks)
        self.assertEqual(len(idx), len(set(idx)))
        self.assertEqual(idx, ref_select(rows, pred))
        self.assertEqual(stats.rows_selected, len(idx))

    def test_sparse_skip_uses_block_summaries(self):
        # Blocks whose min/max cannot intersect the range must be skipped
        # without touching any plane word.
        t, _ = build(n=WORD_BITS * 4, seed=99)
        target_col = t.columns["a"]
        # Force disjoint value bands per block.
        bands = [(-1000, -900), (0, 100), (2000, 2100), (5000, 5100)]
        for block, (lo, hi) in enumerate(bands):
            target_col.block_min[block] = lo
            target_col.block_max[block] = hi
        pred = Predicate([Range("a", low=4000, high=6000)])
        _, stats = t.selection(pred)
        # Only the last block can possibly match: one touched, three skipped.
        self.assertEqual(stats.touched_blocks, 1)
        self.assertEqual(stats.skipped_blocks, 3)

    def test_empty_predicate_selects_all_live_rows(self):
        t, rows = build()
        masks, stats = t.selection(Predicate())
        idx = selected_indices(masks)
        self.assertEqual(len(idx), len(rows))
        self.assertEqual(stats.rows_selected, len(rows))

    def test_invalid_combinator(self):
        with self.assertRaises(ValueError):
            Predicate([Range("a")], combinator="nope")


if __name__ == "__main__":
    unittest.main()
