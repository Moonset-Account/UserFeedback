"""Unit tests for the time model and the antichain projection."""

from __future__ import annotations

import unittest

from progress_tracker import (
    EDGE_DELTAS,
    FUTURE,
    Antichain,
    Edge,
    ProductOrder,
    Time,
    TimeBounds,
)


class TimeOrderingTests(unittest.TestCase):
    def test_equality(self) -> None:
        self.assertTrue(Time(2, 3) == Time(2, 3))
        self.assertFalse(Time(2, 3) == Time(3, 2))

    def test_coordinatewise_before(self) -> None:
        self.assertTrue(Time(1, 1).lt(Time(2, 2)))
        self.assertTrue(Time(1, 1).leq(Time(1, 1)))
        self.assertTrue(Time(1, 5).leq(Time(4, 5)))

    def test_incomparable_times(self) -> None:
        a, b = Time(0, 5), Time(4, 0)
        self.assertTrue(a.inconsistent(b))
        self.assertTrue(b.inconsistent(a))
        self.assertFalse(a.leq(b))
        self.assertFalse(b.leq(a))
        self.assertFalse(a.lt(b))

    def test_meet_and_join(self) -> None:
        a, b = Time(0, 5), Time(4, 0)
        self.assertEqual(a.join(b), Time(4, 5))
        self.assertEqual(a.meet(b), Time(0, 0))

    def test_step(self) -> None:
        self.assertEqual(Time(1, 2).step(1, 0), Time(2, 2))
        self.assertEqual(Time(1, 2).step(0, 1), Time(1, 3))
        self.assertEqual(Time(1, 2).step(0, 0), Time(1, 2))

    def test_rejects_negative_and_non_int(self) -> None:
        with self.assertRaises(ValueError):
            Time(-1, 0)
        with self.assertRaises(ValueError):
            Time(0, -1)
        with self.assertRaises(TypeError):
            Time(1.5, 0)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Time(True, 0)  # type: ignore[arg-type]

    def test_future_is_bottom(self) -> None:
        self.assertEqual(FUTURE, Time(0, 0))
        for t in (Time(0, 0), Time(3, 7), Time(7, 3)):
            self.assertTrue(FUTURE.leq(t))


class TimeBoundsTests(unittest.TestCase):
    def test_contains(self) -> None:
        box = TimeBounds(Time(1, 1), Time(5, 5))
        self.assertTrue(box.contains(Time(1, 1)))
        self.assertTrue(box.contains(Time(5, 5)))
        self.assertFalse(box.contains(Time(0, 0)))
        self.assertFalse(box.contains(Time(6, 3)))

    def test_clamps_only_upper(self) -> None:
        box = TimeBounds(Time(2, 2), Time(5, 5))
        self.assertTrue(box.clamps(Time(0, 0)))
        self.assertFalse(box.clamps(Time(6, 0)))
        self.assertFalse(box.clamps(Time(0, 6)))

    def test_inverted_bounds_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TimeBounds(Time(5, 5), Time(1, 1))
        with self.assertRaises(ValueError):
            TimeBounds(Time(3, 0), Time(2, 5))


class AntichainTests(unittest.TestCase):
    def test_normalises_to_minimal_frontier(self) -> None:
        chain = Antichain([Time(1, 1), Time(2, 2), Time(3, 3)])
        self.assertEqual(chain.times, (Time(1, 1),))

    def test_incomparable_times_all_survive(self) -> None:
        anti = Antichain([Time(0, 5), Time(4, 0)])
        self.assertEqual(anti.times, (Time(0, 5), Time(4, 0)))
        self.assertEqual(len(anti), 2)

    def test_covers_is_coordinatewise(self) -> None:
        anti = Antichain([Time(0, 5), Time(4, 0)])
        self.assertTrue(anti.covers(Time(0, 5)))
        self.assertTrue(anti.covers(Time(3, 5)))
        self.assertFalse(anti.covers(Time(0, 4)))
        self.assertFalse(anti.covers(Time(3, 4)))

    def test_add_evicts_dominated(self) -> None:
        anti = Antichain([Time(4, 0)])
        grown = anti.add(Time(1, 1))
        self.assertEqual(grown.times, (Time(1, 1), Time(4, 0)))
        # (5,5) dominates both, leaving a single minimal element
        self.assertEqual(Antichain([Time(1, 1), Time(4, 0)]).add(Time(0, 0)).times,
                         (Time(0, 0),))

    def test_add_covered_time_is_noop(self) -> None:
        anti = Antichain([Time(0, 5)])
        self.assertEqual(anti.add(Time(0, 7)).times, (Time(0, 5),))

    def test_union_is_minimal_union(self) -> None:
        left = Antichain([Time(0, 5)])
        right = Antichain([Time(5, 0)])
        self.assertEqual(left.union(right).times, (Time(0, 5), Time(5, 0)))

    def test_drop_removes_exactly_one_point(self) -> None:
        anti = Antichain([Time(0, 5), Time(4, 0)])
        reduced = anti.drop(Time(0, 5))
        self.assertEqual(reduced.times, (Time(4, 0),))
        self.assertEqual(anti.times, (Time(0, 5), Time(4, 0)))  # immutable

    def test_drop_rejects_interior_point(self) -> None:
        anti = Antichain([Time(0, 0), Time(4, 0)])
        with self.assertRaises(KeyError):
            anti.drop(Time(4, 0))

    def test_drop_of_lingering_point_does_not_revive_successors(self) -> None:
        # (0, 1) is the minimal point; (0, 2) is dominated and not part of the
        # frontier.  Dropping (0, 1) must not expose (0, 2): the work that
        # point would have produced never happens either.
        anti = Antichain([Time(0, 1), Time(0, 2), Time(1, 0)])
        self.assertEqual(anti.times, (Time(0, 1), Time(1, 0)))
        reduced = anti.drop(Time(0, 1))
        self.assertEqual(reduced.times, (Time(1, 0),))
        self.assertFalse(reduced.covers(Time(0, 2)))

    def test_empty(self) -> None:
        empty = Antichain()
        self.assertFalse(empty)
        self.assertEqual(empty.times, ())
        self.assertFalse(empty.covers(Time(0, 0)))

    def test_greatest_only_for_chain(self) -> None:
        self.assertEqual(Antichain([Time(2, 2)]).greatest(), Time(2, 2))
        self.assertIsNone(Antichain([Time(0, 5), Time(5, 0)]).greatest())

    def test_rejects_non_time(self) -> None:
        with self.assertRaises(TypeError):
            Antichain([(1, 2)])  # type: ignore[list-item]


class EdgeTests(unittest.TestCase):
    def test_supported_transforms(self) -> None:
        self.assertEqual(EDGE_DELTAS, ((0, 0), (1, 0), (0, 1)))
        self.assertEqual(Edge("A", "B", (1, 0)).transform(Time(2, 3)), Time(3, 3))
        self.assertEqual(Edge("A", "B", (0, 1)).transform(Time(2, 3)), Time(2, 4))
        self.assertEqual(Edge("A", "B", (0, 0)).transform(Time(2, 3)), Time(2, 3))

    def test_rejects_both_coordinates(self) -> None:
        with self.assertRaises(ValueError):
            Edge("A", "B", (1, 1))
        with self.assertRaises(ValueError):
            Edge("A", "B", (2, 3))

    def test_larger_single_axis_stride_allowed(self) -> None:
        edge = Edge("A", "B", (2, 0))
        self.assertTrue(edge.increments_any)
        self.assertEqual(edge.transform(Time(1, 4)), Time(3, 4))

    def test_rejects_negative_delta(self) -> None:
        with self.assertRaises(ValueError):
            Edge("A", "B", (-1, 0))

    def test_self_loop_requires_feedback(self) -> None:
        with self.assertRaises(ValueError):
            Edge("A", "A", (1, 0))
        self.assertTrue(Edge("A", "A", (1, 0), feedback=True).feedback)

    def test_increments_any(self) -> None:
        self.assertFalse(Edge("A", "B", (0, 0)).increments_any)
        self.assertTrue(Edge("A", "B", (1, 0)).increments_any)


class ProductOrderTests(unittest.TestCase):
    def test_advance_tracks_frontier(self) -> None:
        order = ProductOrder()
        self.assertEqual(order.advance_to(Time(0, 5)), ())
        self.assertEqual(order.advance_to(Time(5, 0)), ())
        self.assertEqual(order.frontier.times, (Time(0, 5), Time(5, 0)))
        # (6, 1) supersedes the incomparable (5, 0) but not (0, 5).
        superseded = order.advance_to(Time(6, 1))
        self.assertEqual(superseded, (Time(5, 0),))
        self.assertEqual(order.frontier.times, (Time(0, 5), Time(6, 1)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
