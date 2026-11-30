import unittest

from privacy_light.intervals import (
    merge_intervals,
    intersect_interval_sets,
    subtract_interval_sets,
    intervals_length,
)


class TestIntervalSets(unittest.TestCase):
    def test_merge_touching_and_overlapping(self):
        self.assertEqual(
            merge_intervals([(1, 3), (3, 5), (8, 9), (2, 4)]),
            [(1, 5), (8, 9)],
        )

    def test_merge_drops_empty(self):
        self.assertEqual(merge_intervals([(4, 4), (1, 2), (2, 2)]), [(1, 2)])

    def test_intersect(self):
        a = [(0, 10), (20, 30)]
        b = [(5, 12), (22, 28)]
        self.assertEqual(intersect_interval_sets(a, b), [(5, 10), (22, 28)])

    def test_intersect_empty(self):
        self.assertEqual(intersect_interval_sets([(0, 1)], [(2, 3)]), [])

    def test_subtract_splits_intervals(self):
        base = [(0, 10)]
        cut = [(2, 4), (6, 8)]
        self.assertEqual(subtract_interval_sets(base, cut), [(0, 2), (4, 6), (8, 10)])

    def test_subtract_cut_covering_base(self):
        self.assertEqual(subtract_interval_sets([(2, 5)], [(0, 10)]), [])

    def test_length(self):
        self.assertEqual(intervals_length([(1, 4), (10, 15)]), 8)


if __name__ == "__main__":
    unittest.main()
