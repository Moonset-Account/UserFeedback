"""Tests for :func:`handwriting_order.analyze` and the feasible timeline."""

import unittest

import handwriting_order as hw
from tests.verify import verify


def two_writer_crossing(defer_cost):
    a = hw.Stroke("A", "w1", ("X",))
    b = hw.Stroke("B", "w2", ("X",))
    x = hw.Crossing("X", "A", "B", "A", defer_cost)
    return hw.Problem([a, b], [x])


class SingleCrossingTests(unittest.TestCase):
    def test_trusted_crossing_upper_passes_second(self):
        solution = hw.analyze(two_writer_crossing(0))
        verify(two_writer_crossing(0), solution)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.deferred, ())
        self.assertTrue(solution.verdicts["X"].trusted)
        self.assertFalse(solution.verdicts["X"].upper_pass_earlier)

    def test_timeline_has_every_event_once(self):
        solution = hw.analyze(two_writer_crossing(0))
        expected = {
            ("down", "A"), ("pass", "A", "X"), ("up", "A"),
            ("down", "B"), ("pass", "B", "X"), ("up", "B"),
        }
        self.assertEqual(set(solution.timeline), expected)
        self.assertEqual(len(solution.timeline), 6)

    def test_review_is_per_crossing(self):
        solution = hw.analyze(two_writer_crossing(0))
        lines = solution.crossing_review()
        self.assertEqual(len(lines), 1)
        self.assertIn("X", lines[0])


class DeferCostTests(unittest.TestCase):
    def test_free_defer_keeps_cost_zero(self):
        solution = hw.analyze(two_writer_crossing(0))
        # With zero cost, deferring is as cheap as trusting. The solver is
        # free to trust the observation, but must never pay for it.
        self.assertEqual(solution.total_cost, 0)

    def test_costly_defer_pays(self):
        problem = two_writer_crossing(10)
        solution = hw.analyze(problem)
        verify(problem, solution)
        # Cheapest explanation trusts the crossing: upper passes second.
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.deferred, ())

    def test_two_costly_crossings_can_both_be_trusted(self):
        # Independent crossings never force a defer: cost stays 0.
        s = hw.Stroke("S", "w0", ("XA", "XB"))
        a = hw.Stroke("A", "w1", ("XA",))
        b = hw.Stroke("B", "w2", ("XB",))
        xa = hw.Crossing("XA", "S", "A", "A", 3)
        xb = hw.Crossing("XB", "S", "B", "B", 7)
        problem = hw.Problem([s, a, b], [xa, xb])
        solution = hw.analyze(problem)
        verify(problem, solution)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.deferred, ())


class DirectionTests(unittest.TestCase):
    def _skeleton(self, orders):
        s = hw.Stroke("S", "w0", ("X", "Y"))
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ("Y",))
        # X: S on top -> A_X < S_X.   Y: B on top -> S_Y < B_Y.
        x = hw.Crossing("X", "S", "A", "S", 9)
        y = hw.Crossing("Y", "S", "B", "B", 9)
        return hw.Problem([s, a, b], [x, y], orders)

    def test_canonical_direction_feasible(self):
        # A entirely before B -> A_X < B_Y; S_X/S_Y remain free, so S's
        # listed order X-then-Y is usable and no observation is deferred.
        problem = self._skeleton([hw.EventOrder("A", "up", "B", "down")])
        solution = hw.analyze(problem)
        verify(problem, solution)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.direction_choices.get("S", 0), 0)

    def test_direction_flip_forced_by_known_order(self):
        # B entirely before A -> S_Y < B_Y < A_X < S_X, so S must be
        # traversed Y-then-X, the reverse of its listed crossing order.
        problem = self._skeleton([hw.EventOrder("B", "up", "A", "down")])
        solution = hw.analyze(problem)
        verify(problem, solution)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.direction_choices.get("S", 0), 1)
        pos = {e: i for i, e in enumerate(solution.timeline)}
        self.assertLess(pos[("pass", "S", "Y")], pos[("pass", "S", "X")])


    def test_same_writer_crossing_consistent_layer(self):
        # The same writer can cross their own earlier stroke: sequential
        # strokes mean the earlier one is necessarily underneath.
        early = hw.Stroke("E", "w", ("X",))
        late = hw.Stroke("L", "w", ("X",))
        x = hw.Crossing("X", "E", "L", "L", 5)  # L on top -> L passes second
        p = hw.Problem([early, late], [x])
        solution = hw.analyze(p)
        verify(p, solution)
        self.assertEqual(solution.total_cost, 0)
        # Writer order must put E before L.
        order = solution.writer_orders["w"]
        self.assertEqual(order, ("E", "L"))

    def test_same_writer_crossing_layer_selects_writer_order(self):
        early = hw.Stroke("E", "w", ("X",))
        late = hw.Stroke("L", "w", ("X",))
        # "E on top" means E was drawn later, so L must come first; the
        # writer order is free, so this stays cost-free.
        x = hw.Crossing("X", "E", "L", "E", 2)
        p = hw.Problem([early, late], [x])
        solution = hw.analyze(p)
        verify(p, solution)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.deferred, ())
        self.assertEqual(solution.writer_orders["w"], ("L", "E"))


class WriterExclusionTests(unittest.TestCase):
    def test_same_writer_strokes_do_not_overlap(self):
        p = hw.Problem(
            [hw.Stroke("S1", "w", ()), hw.Stroke("S2", "w", ())], []
        )
        solution = hw.analyze(p)
        verify(p, solution)
        order = solution.writer_orders["w"]
        self.assertEqual(set(order), {"S1", "S2"})
        self.assertEqual(solution.total_cost, 0)

    def test_interleaved_writers(self):
        # Writers may interleave: the only constraint is that each writer has
        # at most one stroke in progress, so w1 and w2 can each be writing
        # while the other is between strokes.  The ink claim fixes pass order.
        long_s = hw.Stroke("L", "w1", ("X",))
        short = hw.Stroke("Q", "w2", ("X",))
        x = hw.Crossing("X", "L", "Q", "Q", 10)  # Q on top -> Q passes second
        p = hw.Problem([long_s, short], [x])
        solution = hw.analyze(p)
        verify(p, solution)
        pos = {e: i for i, e in enumerate(solution.timeline)}
        self.assertLess(pos[("pass", "L", "X")], pos[("pass", "Q", "X")])
        self.assertEqual(solution.total_cost, 0)
        # Neither stroke of w1 exists, so no writer-order violation is possible;
        # both writers' strokes simply must not overlap themselves (trivially true).
        self.assertEqual(set(solution.writer_orders), {"w1", "w2"})


class KnownOrderTests(unittest.TestCase):
    def test_known_order_forces_defer(self):
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ("X",))
        x = hw.Crossing("X", "A", "B", "A", 4)  # A on top -> A passes second
        # But A must entirely precede B, so A passes first -> conflict.
        orders = [hw.EventOrder("A", "up", "B", "down")]
        p = hw.Problem([a, b], [x], orders)
        solution = hw.analyze(p)
        verify(p, solution)
        self.assertEqual(solution.total_cost, 4)
        self.assertEqual(solution.deferred, ("X",))
        # Even though deferred, the timeline still has A passing first.
        self.assertTrue(solution.verdicts["X"].upper_pass_earlier)
        self.assertFalse(
            solution.verdicts["X"].consistent_with_observation
        )

    def test_known_down_before_up(self):
        a = hw.Stroke("A", "w1", ())
        b = hw.Stroke("B", "w2", ())
        orders = [hw.EventOrder("A", "down", "B", "up")]
        p = hw.Problem([a, b], [], orders)
        solution = hw.analyze(p)
        verify(p, solution)
        pos = {e: i for i, e in enumerate(solution.timeline)}
        self.assertLess(pos[("down", "A")], pos[("up", "B")])


class InfeasibleTests(unittest.TestCase):
    def test_contradictory_known_orders(self):
        a = hw.Stroke("A", "w1", ())
        b = hw.Stroke("B", "w2", ())
        orders = [
            hw.EventOrder("A", "up", "B", "down"),
            hw.EventOrder("B", "up", "A", "down"),
        ]
        p = hw.Problem([a, b], [], orders)
        with self.assertRaises(hw.InfeasibleProblem):
            hw.analyze(p)

    def test_known_order_inside_stroke(self):
        # Stroke A must have its pen-down after its own pen-up: impossible.
        a = hw.Stroke("A", "w1", ())
        orders = [hw.EventOrder("A", "up", "A", "down")]
        p = hw.Problem([a], [], orders)
        with self.assertRaises(hw.InfeasibleProblem):
            hw.analyze(p)


class SearchLimitTests(unittest.TestCase):
    def test_tiny_limit_raises(self):
        a = hw.Stroke("A", "w1", ("X",))
        b = hw.Stroke("B", "w2", ("X",))
        x = hw.Crossing("X", "A", "B", "A", 1)
        p = hw.Problem([a, b], [x])
        with self.assertRaises(hw.SearchLimitExceeded):
            hw.analyze(p, search_limit=1)


if __name__ == "__main__":
    unittest.main()
