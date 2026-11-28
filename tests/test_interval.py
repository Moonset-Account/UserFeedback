"""Unit tests for the decisecond Interval value object."""

import unittest

from federated_time import Interval


class TestInterval(unittest.TestCase):
    def test_endpoints_out_of_order_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Interval(20, 10)

    def test_empty_when_degenerate_point_excluded(self) -> None:
        self.assertTrue(Interval(100, 100, True, False).is_empty)
        self.assertTrue(Interval(100, 100, False, True).is_empty)
        self.assertTrue(Interval(100, 100, False, False).is_empty)
        # A point interval with both endpoints inclusive is non-empty.
        self.assertFalse(Interval(100, 100, True, True).is_empty)
        # Any interval with positive width is non-empty.
        self.assertFalse(Interval(100, 101).is_empty)

    def test_contains_respects_inclusivity(self) -> None:
        half_open = Interval(100, 200, True, False)
        self.assertTrue(half_open.contains(100))
        self.assertTrue(half_open.contains(150))
        self.assertFalse(half_open.contains(200))
        self.assertFalse(half_open.contains(99))

        closed = Interval(100, 200, True, True)
        self.assertTrue(closed.contains(200))

        open_left = Interval(100, 200, False, True)
        self.assertFalse(open_left.contains(100))
        self.assertTrue(open_left.contains(200))

    def test_intersect_half_open_buckets(self) -> None:
        # [190, 210) intersect [100, 200) = [190, 200)
        result = Interval(190, 210, True, False).intersect(
            Interval(100, 200, True, False)
        )
        self.assertEqual((result.lo, result.hi), (190, 200))
        self.assertTrue(result.lo_inclusive)
        self.assertFalse(result.hi_inclusive)

    def test_intersect_at_excluded_boundary_is_empty(self) -> None:
        # Reading exactly on the expiry second, exclusive upper boundary.
        result = Interval(200, 210, True, False).intersect(
            Interval(100, 200, True, False)
        )
        self.assertEqual((result.lo, result.hi), (200, 200))
        self.assertTrue(result.is_empty)

    def test_intersect_at_included_boundary_is_point(self) -> None:
        # Reading exactly on the expiry second, inclusive upper boundary.
        result = Interval(200, 210, True, False).intersect(
            Interval(100, 200, True, True)
        )
        self.assertEqual((result.lo, result.hi), (200, 200))
        self.assertTrue(result.lo_inclusive)
        self.assertTrue(result.hi_inclusive)
        self.assertFalse(result.is_empty)

    def test_intersect_open_tied_endpoints_yields_open_span(self) -> None:
        # Both intervals share the (100, 200) geometry; AND on inclusivity
        # yields the open span (100, 200), which still contains interior points.
        result = Interval(100, 200, False, True).intersect(
            Interval(100, 200, True, False)
        )
        self.assertEqual((result.lo, result.hi), (100, 200))
        self.assertFalse(result.lo_inclusive)
        self.assertFalse(result.hi_inclusive)
        self.assertFalse(result.is_empty)

    def test_intersect_degenerate_open_point_is_empty(self) -> None:
        # Two single-point intervals at 200: one excludes it, so the AND is empty.
        result = Interval(200, 200, False, False).intersect(
            Interval(200, 200, True, False)
        )
        self.assertTrue(result.is_empty)

    def test_intersect_disjoint_intervals_returns_empty(self) -> None:
        result = Interval(260, 270, True, False).intersect(
            Interval(100, 200, True, False)
        )
        self.assertTrue(result.is_empty)
        self.assertEqual(result.lo, result.hi)

    def test_subset_strict_inclusivity(self) -> None:
        window = Interval(100, 200, True, False)
        self.assertTrue(Interval(140, 200, True, False).is_subset_of(window))
        # Only reaching beyond an excluded endpoint breaks the subset.
        self.assertFalse(Interval(140, 201, True, False).is_subset_of(window))
        # The same geometry against a closed upper endpoint is a subset.
        closed_window = Interval(100, 200, True, True)
        self.assertTrue(Interval(140, 200, True, False).is_subset_of(closed_window))
        # Crossing either endpoint fails subset.
        self.assertFalse(Interval(90, 150, True, False).is_subset_of(window))
        self.assertFalse(Interval(150, 210, True, False).is_subset_of(window))
        # Empty sets are subsets of everything.
        self.assertTrue(Interval(300, 300, True, False).is_subset_of(window))

    def test_to_seconds_and_str(self) -> None:
        iv = Interval(195, 200, True, False)
        self.assertEqual(iv.to_seconds(), (19.5, 20.0, True, False))
        self.assertEqual(str(iv), "[19.5s, 20s)")
        self.assertEqual(str(Interval(100, 200, False, True)), "(10s, 20s]")


if __name__ == "__main__":
    unittest.main()
