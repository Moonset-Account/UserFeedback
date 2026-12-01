"""Decoder unit tests: peeling conditions, provisional dedup, stall, review."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import set_reconcile as sr  # noqa: E402
from set_reconcile.decoder import (  # noqa: E402
    decode_bucket,
    review_bucket,
    subtract_cells,
    exact_bucket_diff,
    ProvisionalBook,
)
from set_reconcile.celltable import DeltaCell, build_bucket_table  # noqa: E402


def explicit_config(mapping, num_buckets=1, cells_per_bucket=12):
    return sr.ReconcileConfig(
        num_buckets=num_buckets,
        cells_per_bucket=cells_per_bucket,
        cell_mapping=sr.ExplicitThreeCellMapping(mapping),
    )


class TestSinglePeel(unittest.TestCase):
    def test_peel_local_only_singleton_cell(self):
        cfg = explicit_config({7: (0, 1, 2)}, cells_per_bucket=6)
        ck = cfg.check_value(7)
        delta = [
            DeltaCell(1, 7, ck),
            DeltaCell(1, 7, ck),
            DeltaCell(1, 7, ck),
            DeltaCell(0, 0, 0),
            DeltaCell(0, 0, 0),
            DeltaCell(0, 0, 0),
        ]
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[7, 8, 9], config=cfg
        )
        self.assertEqual(result.status, "decoded_zero")
        self.assertEqual(result.provisional, {7: 1})
        self.assertEqual(len(result.steps), 1)
        self.assertTrue(all(c.is_zero() for c in delta))

    def test_peel_peer_only_negative(self):
        cfg = explicit_config({7: (0, 1, 2)}, cells_per_bucket=6)
        ck = cfg.check_value(7)
        delta = [DeltaCell(-1, 7, ck) for _ in range(3)] + [
            DeltaCell(0, 0, 0) for _ in range(3)
        ]
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[7], config=cfg
        )
        self.assertEqual(result.status, "decoded_zero")
        self.assertEqual(result.provisional, {7: -1})
        self.assertTrue(all(c.is_zero() for c in delta))

    def test_check_mismatch_blocks_peel(self):
        cfg = explicit_config({7: (0, 1, 2)}, cells_per_bucket=6)
        delta = [DeltaCell(1, 7, 0xDEADBEEF) for _ in range(3)] + [
            DeltaCell(0, 0, 0) for _ in range(3)
        ]
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[7], config=cfg
        )
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.provisional, {})

    def test_revealed_id_must_be_candidate(self):
        cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=6)
        delta = [DeltaCell(1, 999, cfg.check_value(999))] + [
            DeltaCell(0, 0, 0) for _ in range(5)
        ]
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[1, 2, 3], config=cfg
        )
        self.assertEqual(result.status, "stalled")

    def test_peel_cell_must_be_in_mapping(self):
        # id 7 maps to cells (0,1,2); cell 4 carries a singleton-shaped delta
        # for 7 but is not one of its cells -> must not peel there.
        cfg = explicit_config({7: (0, 1, 2)}, cells_per_bucket=6)
        ck = cfg.check_value(7)
        delta = [DeltaCell(0, 0, 0)] * 4 + [DeltaCell(1, 7, ck), DeltaCell(0, 0, 0)]
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[7], config=cfg
        )
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.provisional, {})


class TestProvisionalBook(unittest.TestCase):
    def test_same_id_recorded_once(self):
        book = ProvisionalBook()
        e1, created1 = book.record(5, 1, 0)
        e2, created2 = book.record(5, 1, 2)
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertIs(e1, e2)
        self.assertEqual(len(book), 1)
        self.assertEqual(book.as_sides(), {5: 1})
        self.assertEqual(book.duplicate_appearances, [(5, 2, 1)])
        self.assertEqual(e1.sources, [0, 2])

    def test_conflicting_direction_raises(self):
        book = ProvisionalBook()
        book.record(5, 1, 0)
        with self.assertRaises(sr.ProvisionalConflict):
            book.record(5, -1, 1)

    def test_decoder_dedups_repeated_appearance(self):
        # Two cells initially expose the same id (batch-style snapshot); the
        # book collapses it to one provisional record.  Driving decode with a
        # pre-filled book simulates duplicate appearances across cells.
        cfg = explicit_config({7: (0, 1, 2)}, cells_per_bucket=6)
        ck = cfg.check_value(7)
        delta = [DeltaCell(1, 7, ck) for _ in range(3)] + [DeltaCell(0, 0, 0)] * 3
        book = ProvisionalBook()
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=[7], config=cfg, book=book
        )
        self.assertEqual(len(result.provisional), 1)
        self.assertEqual(result.provisional[7], 1)


class TestStallCrafted(unittest.TestCase):
    def test_ambiguous_net_count_one_with_three_items_stalls(self):
        # Every id uses all three cells; local {2,4} vs peer {6}:
        # count delta = +1 but id XOR = 2^4^6 = 0 (not a candidate), so no
        # single-difference peel is possible -> stall -> detail fallback.
        cfg = sr.ReconcileConfig(
            num_buckets=1,
            cells_per_bucket=3,
            cell_mapping=sr.ConstantThreeCellMapping((0, 1, 2)),
        )
        candidates = [2, 4, 6, 8]
        local_table = build_bucket_table(
            round_id="R", bucket=0, candidates_in_bucket=candidates,
            confirmed_ids={2, 4}, config=cfg,
        )
        peer_table = build_bucket_table(
            round_id="R", bucket=0, candidates_in_bucket=candidates,
            confirmed_ids={6}, config=cfg,
        )
        delta = subtract_cells(local_table.cells, peer_table.cells)
        self.assertEqual([c.count for c in delta], [1, 1, 1])
        self.assertEqual([c.id_xor for c in delta], [0, 0, 0])
        result = decode_bucket(
            bucket=0, delta=delta, candidates_in_bucket=candidates, config=cfg
        )
        self.assertEqual(result.status, "stalled")
        self.assertEqual(result.provisional, {})
        self.assertIsNotNone(result.reason)


class TestReviewAndExactDiff(unittest.TestCase):
    def test_review_reconstructs_peer_and_accepts(self):
        cfg = sr.ReconcileConfig(num_buckets=1, cells_per_bucket=6)
        candidates = [7, 9, 11]
        # Local has {7, 9}; peeling yields 7 local-only and 11 peer-only, so
        # reconstructed peer list is {9, 11}.
        provisional = {7: 1, 11: -1}
        received = sr.ListDigest.of_ids("R", 0, candidates, {9, 11})
        review = review_bucket(
            round_id="R", bucket=0, candidates_in_bucket=candidates,
            local_ids={7, 9}, provisional=provisional, received_digest=received,
        )
        self.assertTrue(review.ok, review.reason)

    def test_review_detects_mismatch(self):
        candidates = [7, 9, 11]
        # Provisional {7:+1} reconstructs peer list {9}; advertising an empty
        # peer list must be detected as a bucket digest mismatch.
        received = sr.ListDigest.of_ids("R", 0, candidates, set())
        review = review_bucket(
            round_id="R", bucket=0, candidates_in_bucket=candidates,
            local_ids={7, 9}, provisional={7: 1}, received_digest=received,
        )
        self.assertFalse(review.ok)
        self.assertIn("mismatch", review.reason)

    def test_review_identity_checks(self):
        received = sr.ListDigest.of_ids("OTHER", 0, [1, 2], {1})
        review = review_bucket(
            round_id="R", bucket=0, candidates_in_bucket=[1, 2],
            local_ids={1}, provisional={}, received_digest=received,
        )
        self.assertFalse(review.ok)

    def test_exact_bucket_diff(self):
        lo, po = exact_bucket_diff({1, 2, 3}, {2, 3, 4})
        self.assertEqual(lo, {1})
        self.assertEqual(po, {4})


if __name__ == "__main__":
    unittest.main(verbosity=2)
