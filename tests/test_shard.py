"""Tests for the shard simulator's own contract."""

import unittest
from fractions import Fraction

from nucleus_gateway import (
    InvalidRequestError,
    OutOfRangeError,
    Shard,
    ShardTable,
    StaleVersionError,
    TransientShardError,
)


class ShardListingTests(unittest.TestCase):
    def test_listing_sorts_by_weight_desc_then_token_asc(self):
        shard = Shard("s", {9: "2", 3: "2", 7: "5", 1: "0", 4: "2"})
        self.assertEqual([e.token_id for e in shard.entries], [7, 3, 4, 9, 1])
        self.assertEqual([e.weight for e in shard.entries],
                         [Fraction(5), Fraction(2), Fraction(2), Fraction(2), Fraction(0)])

    def test_zero_weight_entries_are_kept_and_count(self):
        shard = Shard("s", {0: 0, 1: 0, 2: 0})
        self.assertEqual(shard.total_entries, 3)
        self.assertEqual(shard.shard_weight, 0)

    def test_shard_weight_sums_every_entry_exactly(self):
        shard = Shard("s", {0: "1/3", 1: "1/6", 2: "1/2", 3: "0"})
        self.assertEqual(shard.shard_weight, Fraction(1))

    def test_rejects_duplicate_and_negative(self):
        with self.assertRaises(InvalidRequestError):
            Shard("s", [(1, 1), (1, 2)])
        with self.assertRaises(InvalidRequestError):
            Shard("s", {1: "-1/2"})
        with self.assertRaises(TypeError):
            Shard("s", {1: 0.5})
        with self.assertRaises(InvalidRequestError):
            Shard("s", {-1: 1})


class ShardPageTests(unittest.TestCase):
    def setUp(self):
        self.shard = Shard("s", {5: "4", 1: "4", 2: "2", 8: "2", 6: "0"})

    def test_page_slice_and_bound(self):
        page = self.shard.page(0, 2)
        self.assertEqual([e.token_id for e in page.entries], [1, 5])
        self.assertEqual(page.total_entries, 5)
        self.assertEqual(page.shard_weight, 12)
        self.assertEqual(page.returned_weight, 8)
        self.assertTrue(page.has_more)
        # Unread head is token 2 (weight 2), the smallest token among weight 2.
        self.assertEqual((page.bound_weight, page.bound_token), (Fraction(2), 2))
        self.assertEqual(page.next_offset, 2)

    def test_last_page_has_no_bound(self):
        page = self.shard.page(4, 10)
        self.assertEqual([e.token_id for e in page.entries], [6])
        self.assertFalse(page.has_more)
        self.assertIsNone(page.bound_token)
        self.assertIsNone(page.bound_key)

    def test_bound_includes_zero_weight_tail(self):
        page = self.shard.page(0, 4)
        self.assertTrue(page.has_more)
        self.assertEqual((page.bound_weight, page.bound_token), (Fraction(0), 6))

    def test_pages_tile_the_listing_without_gaps(self):
        recovered = []
        offset = 0
        while True:
            page = self.shard.page(offset, 2)
            recovered.extend(page.entries)
            if not page.has_more:
                break
            offset = page.next_offset
        self.assertEqual([e.token_id for e in recovered], [e.token_id for e in self.shard.entries])

    def test_offset_past_end_is_rejected(self):
        with self.assertRaises(OutOfRangeError):
            self.shard.page(6, 2)

    def test_pinned_version_must_match(self):
        with self.assertRaises(StaleVersionError) as ctx:
            self.shard.page(0, 2, version=99)
        self.assertEqual(ctx.exception.current, 1)
        self.assertEqual(ctx.exception.requested, 99)

    def test_retry_returns_identical_bytes_after_transient_error(self):
        expected = self.shard.page(1, 2).to_json()
        self.shard.fail_next(1, offset=1, message="timeout")
        with self.assertRaises(TransientShardError):
            self.shard.page(1, 2)
        self.assertEqual(self.shard.page(1, 2).to_json(), expected)

    def test_version_bump_changes_listing(self):
        self.shard.publish({0: 1, 1: 1}, version=2)
        self.assertEqual(self.shard.version, 2)
        self.assertEqual(self.shard.total_entries, 2)
        with self.assertRaises(StaleVersionError) as ctx:
            self.shard.page(0, 1, version=1)
        self.assertEqual(ctx.exception.current, 2)

    def test_publish_without_entries_keeps_weights(self):
        before = self.shard.shard_weight
        self.shard.publish()
        self.assertEqual(self.shard.version, 2)
        self.assertEqual(self.shard.shard_weight, before)


class ShardTableTests(unittest.TestCase):
    def test_partition_is_enforced(self):
        with self.assertRaises(InvalidRequestError):
            ShardTable([Shard("a", {1: 1}), Shard("b", {1: 2})])

    def test_duplicate_shard_id_is_rejected(self):
        with self.assertRaises(InvalidRequestError):
            ShardTable([Shard("a", {1: 1}), Shard("a", {2: 1})])

    def test_owner_lookup(self):
        table = ShardTable([Shard("a", {1: 1, 2: 1}), Shard("b", {3: 1})])
        self.assertEqual(table.owner_of(2), "a")
        self.assertEqual(table.owner_of(3), "b")
        self.assertIsNone(table.owner_of(4))

    def test_empty_table_rejected(self):
        with self.assertRaises(InvalidRequestError):
            ShardTable([])


if __name__ == "__main__":
    unittest.main()
