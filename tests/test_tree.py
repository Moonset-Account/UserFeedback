import math
import random
import unittest

import helpers  # noqa: F401  (sys.path bootstrap for python -I)
from balance import (
    INF,
    NEG_INF,
    IntegerInterval,
    PartitionTree,
    Summary,
    concat,
    identity,
)
from balance.interval import EMPTY_INTERVAL
from helpers import brute_apply, brute_preimage, brute_summary, make_row, make_rows


class BuildAndQueryTests(unittest.TestCase):
    def test_empty_partition_is_identity(self):
        t = PartitionTree([])
        self.assertEqual(t.size, 0)
        self.assertEqual(t.root_summary(), identity())
        self.assertEqual(t.range_summary(0, 0), identity())
        self.assertEqual(t.apply(42), 42)

    def test_single_record_tree(self):
        row = {"op": "add", "c": 1, "lo": 0, "hi": 5}
        t = PartitionTree([row])
        self.assertEqual(t.capacity, 1)
        self.assertEqual(t.apply(2), 3)
        t.reset_counters()
        leaf, path = t.update(0, {"op": "sub", "c": 10, "lo": 0, "hi": 5})
        self.assertEqual(leaf, 1)
        # One-record tree: the leaf is the root and is replaced in place, so no
        # parent merge is needed.
        self.assertEqual(path, [1])
        self.assertEqual(t.merge_count, 0)
        # Range queries still account for the identity merges they perform.
        self.assertEqual(t.apply(8), 2)  # clamp(10 - 8, 0, 5)
        self.assertGreaterEqual(t.merge_count, 1)

    def test_root_matches_brute_force_fold(self):
        rows = make_rows(37, seed=11)
        t = PartitionTree(rows)
        self.assertEqual(t.root_summary(), brute_summary(rows))

    def test_range_queries_match_brute_force(self):
        rows = make_rows(50, seed=12)
        t = PartitionTree(rows)
        rng = random.Random(123)
        for _ in range(40):
            start = rng.randint(0, len(rows))
            end = rng.randint(start, len(rows))
            x = rng.randint(-100, 100)
            self.assertEqual(t.apply(x, start, end), brute_apply(rows, x, start, end))
            self.assertEqual(t.range_summary(start, end), brute_summary(rows, start, end))

    def test_full_range_and_prefixed_suffix_ranges(self):
        rows = make_rows(33, seed=13)
        t = PartitionTree(rows)
        self.assertEqual(t.range_summary(0, 33), t.root_summary())
        for k in range(34):
            self.assertEqual(t.range_summary(0, k), brute_summary(rows, 0, k))
            self.assertEqual(t.range_summary(k, 33), brute_summary(rows, k, 33))


class UpdatePathTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_rows(100, seed=21)
        self.tree = PartitionTree(self.rows)

    def test_update_touches_only_log_n_plus_one_nodes(self):
        index = 37
        leaf, path = self.tree.update(index, make_row(random.Random(99)))
        expected_len = int(math.log2(self.tree.capacity))
        self.assertEqual(leaf, self.tree.capacity + index)
        self.assertEqual(len(path), expected_len)
        self.assertEqual(path[-1], 1)  # root is last
        # Each path node is the parent of the previous one.
        chain = [leaf] + path
        for child, parent in zip(chain, chain[1:]):
            self.assertEqual(child >> 1, parent)
        # One merge per internal node, nothing else.
        self.assertEqual(self.tree.merge_count, expected_len)

    def test_update_matches_rescan_and_siblings_untouched(self):
        index = 58
        before = {
            node: self.tree.node_summary(node)
            for node in range(1, 2 * self.tree.capacity)
        }
        new_row = make_row(random.Random(7))
        leaf, path = self.tree.update(index, new_row)
        self.rows[index] = new_row

        touched = set(path) | {leaf}
        for node in range(1, 2 * self.tree.capacity):
            after = self.tree.node_summary(node)
            if node not in touched:
                self.assertEqual(after, before[node], f"node {node} changed unexpectedly")
        self.assertEqual(self.tree.root_summary(), brute_summary(self.rows))
        rng = random.Random(55)
        for _ in range(25):
            start = rng.randint(0, 100)
            end = rng.randint(start, 100)
            x = rng.randint(-80, 80)
            self.assertEqual(
                self.tree.apply(x, start, end),
                brute_apply(self.rows, x, start, end),
            )

    def test_many_interleaved_updates_stay_consistent(self):
        rng = random.Random(314)
        for _ in range(60):
            index = rng.randrange(100)
            row = make_row(rng)
            self.tree.update(index, row)
            self.rows[index] = row
        self.assertEqual(self.tree.root_summary(), brute_summary(self.rows))
        # Random windows interleave updates and queries.
        for _ in range(40):
            start = rng.randrange(100)
            end = rng.randrange(start, 101)
            x = rng.randint(-200, 200)
            self.assertEqual(
                self.tree.apply(x, start, end),
                brute_apply(self.rows, x, start, end),
            )

    def test_update_out_of_range(self):
        with self.assertRaises(IndexError):
            self.tree.update(100, make_row(random.Random(1)))
        with self.assertRaises(IndexError):
            self.tree.update(-1, make_row(random.Random(1)))


class MergeConsistencyTests(unittest.TestCase):
    def test_node_children_concat_to_node_everywhere(self):
        rows = make_rows(65, seed=41)
        t = PartitionTree(rows)
        for node in range(1, t.capacity):
            self.assertEqual(
                t.node_summary(node),
                concat(t.node_summary(node << 1), t.node_summary(node << 1 | 1)),
            )

    def test_range_summary_associativity_equivalent(self):
        rows = make_rows(40, seed=42)
        t = PartitionTree(rows)
        for cut in (7, 20, 33):
            left = t.range_summary(0, cut)
            right = t.range_summary(cut, 40)
            self.assertEqual(concat(left, right), t.range_summary(0, 40))


class ReverseLookupTreeTests(unittest.TestCase):
    def test_reverse_lookup_matches_exhaustive_scan(self):
        rows = make_rows(25, seed=51)
        t = PartitionTree(rows)
        rng = random.Random(515)
        domain = IntegerInterval(-120, 120)
        for _ in range(30):
            start = rng.randrange(26)
            end = rng.randrange(start, 26)
            target_lo = rng.randint(-40, 40)
            target_hi = rng.randint(target_lo, target_lo + 25)
            got = t.reverse_lookup(target_lo, target_hi, start, end, domain)
            want = brute_preimage(rows, target_lo, target_hi, start, end, domain)
            self.assertEqual(got, want)

    def test_reverse_lookup_unbounded_tails_on_tree(self):
        rows = [
            {"op": "add", "c": 5, "lo": 0, "hi": 10},
            {"op": "sub", "c": 20, "lo": 0, "hi": 10},
        ]
        t = PartitionTree(rows)
        # Row 1 collapses every start into y in [0, 10]; row 2 maps that to
        # [10, 20] clamped to [0, 10], i.e. the constant output 10. Hence the
        # preimage of 10 is the whole integer line, including both saturated
        # input tails of the first record.
        iv = t.reverse_lookup(10, 10)
        self.assertEqual(iv, IntegerInterval(NEG_INF, INF))
        # Output 0 is unreachable from any start.
        self.assertIs(t.reverse_lookup(0, 0), EMPTY_INTERVAL)
        # A sub-range consisting of only the first record still exposes tails.
        self.assertEqual(
            t.reverse_lookup(10, 10, 0, 1), IntegerInterval(5, INF)
        )
        self.assertEqual(
            t.reverse_lookup(0, 0, 0, 1), IntegerInterval(NEG_INF, -5)
        )

    def test_reverse_after_reset(self):
        rows = [
            {"op": "reset", "c": 4, "lo": 0, "hi": 9},
            {"op": "add", "c": 1, "lo": 0, "hi": 9},
        ]
        t = PartitionTree(rows)
        # Constant output 5 regardless of start -> all integers are legal.
        self.assertEqual(t.reverse_lookup(5, 5), IntegerInterval(NEG_INF, INF))
        self.assertIs(t.reverse_lookup(6, 8), EMPTY_INTERVAL)


class BigRandomWindowTests(unittest.TestCase):
    def test_random_windows_on_100k_rows(self):
        n = 100_000
        rows = make_rows(n, seed=2026)
        t = PartitionTree(rows)
        self.assertEqual(t.root_summary(), brute_summary(rows))

        rng = random.Random(202612)
        checked = 0
        for _ in range(60):
            start = rng.randrange(n + 1)
            max_len = min(60, n - start)
            length = rng.randint(0, max_len)
            end = start + length
            x = rng.choice(
                [rng.randint(-500, 500), 10**80, -(10**80), 0, 10**160]
            )
            self.assertEqual(
                t.apply(x, start, end),
                brute_apply(rows, x, start, end),
            )
            checked += 1

        # Edge windows: empty, single row, whole partition tails.
        self.assertEqual(t.apply(123, 0, 0), 123)
        self.assertEqual(t.apply(123, n - 1, n), brute_apply(rows, 123, n - 1, n))
        self.assertEqual(t.apply(123), brute_apply(rows, 123))
        self.assertGreaterEqual(checked, 60)


if __name__ == "__main__":
    unittest.main()
