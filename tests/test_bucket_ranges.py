import unittest

from slo_judge import BucketGrid, BucketRange, InvalidInputError


class BucketRangeTests(unittest.TestCase):
    def test_exact_and_inclusive_intersection_share_boundary_bucket(self) -> None:
        left = BucketRange(0, 1)
        right = BucketRange(1, 2)

        self.assertEqual(left.intersect(right), BucketRange.exact(1))
        self.assertTrue(left.contains(1))
        self.assertTrue(right.contains(1))

    def test_intersection_narrows_overlapping_ranges(self) -> None:
        merged = BucketRange(0, 5).intersect(BucketRange(2, 7))
        self.assertEqual(merged, BucketRange(2, 5))

    def test_disjoint_ranges_have_empty_intersection(self) -> None:
        self.assertIsNone(BucketRange(0, 1).intersect(BucketRange(2, 3)))

    def test_parse_accepts_integer_and_pair(self) -> None:
        self.assertEqual(BucketRange.parse(3), BucketRange.exact(3))
        self.assertEqual(BucketRange.parse([2, 4]), BucketRange(2, 4))
        self.assertEqual(BucketRange.parse((2, 4)), BucketRange(2, 4))

    def test_invalid_ranges_are_rejected(self) -> None:
        with self.assertRaises(InvalidInputError):
            BucketRange(-1, 2)
        with self.assertRaises(InvalidInputError):
            BucketRange(4, 2)
        with self.assertRaises(InvalidInputError):
            BucketRange.parse([1, 2, 3])

    def test_grid_maps_latency_edges_to_right_bucket(self) -> None:
        grid = BucketGrid([0, 10, 50, 100, None], labels=["fast", "medium", "slow", "huge"])
        self.assertEqual(grid.bucket_count, 4)
        self.assertEqual(grid.index_for_latency(0), 0)
        self.assertEqual(grid.index_for_latency(9.999), 0)
        self.assertEqual(grid.index_for_latency(10), 1)
        self.assertEqual(grid.index_for_latency(99.9), 2)
        self.assertEqual(grid.index_for_latency(100), 3)
        self.assertEqual(grid.range_for_latencies(5, 60), BucketRange(0, 2))


if __name__ == "__main__":
    unittest.main()
