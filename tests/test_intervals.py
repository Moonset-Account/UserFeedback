import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recovery_adjudication.intervals import (
    earliest_covered_instant,
    intersection,
    merge,
    normalize,
)


class IntervalTests(unittest.TestCase):
    def test_normalize_rejects_empty_and_backwards(self):
        self.assertEqual(normalize(1, 2), (1, 2))
        self.assertIsNone(normalize(2, 2))
        self.assertIsNone(normalize(3, 2))
        self.assertIsNone(normalize(None, 2))

    def test_merge_overlaps_but_keeps_adjacent_apart(self):
        self.assertEqual(merge([(5, 10), (1, 4), (3, 6)]), [(1, 10)])
        # Half-open adjacency shares no instant: must not be merged.
        self.assertEqual(merge([(1, 4), (4, 8)]), [(1, 4), (4, 8)])

    def test_intersection_basic_common_window(self):
        a = [(1, 10)]
        b = [(4, 12)]
        c = [(2, 7)]
        self.assertEqual(intersection([a, b, c]), [(4, 7)])

    def test_intersection_handles_coverage_gaps(self):
        # Identity 1 has a hole at [5, 7); identity 2 covers the whole span.
        id1 = [(1, 5), (7, 10)]
        id2 = [(2, 9)]
        self.assertEqual(intersection([id1, id2]), [(2, 5), (7, 9)])

    def test_intersection_touching_boundaries_are_empty(self):
        self.assertEqual(intersection([[(1, 5)], [(5, 9)]]), [])

    def test_intersection_with_empty_coverage(self):
        self.assertEqual(intersection([[(1, 2)], []]), [])

    def test_earliest_instant_advances_over_gaps(self):
        windows = [(1, 5), (7, 10)]
        self.assertEqual(earliest_covered_instant(windows, 0, 10), 1)
        self.assertEqual(earliest_covered_instant(windows, 5, 10), 7)
        self.assertIsNone(earliest_covered_instant(windows, 10, 10))
        self.assertIsNone(earliest_covered_instant(windows, 0, 0))
        self.assertEqual(earliest_covered_instant([(1, 5)], 3, 4), 3)


if __name__ == "__main__":
    unittest.main()
