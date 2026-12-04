"""End-to-end scenario mirroring the task statement.

Two people sign one authorisation document.  A few strokes were gone over
again (补划), so a stroke may be crossed by several others, and one signer
may pick the pen up while the other is still writing.  The tests check the
whole pipeline: cheapest deferred-observation set, a crossing-by-crossing
reviewable timeline, and the two-mark precedence verdicts.
"""

import unittest

import handwriting_order as hw
from tests.verify import verify


class DocumentScenarioTests(unittest.TestCase):
    def build(self):
        # Signer 1: a signature of three strokes, the middle one carries two
        # crossings (one with signer 2's underline and one with signer 1's
        # retrace).
        sig_a = hw.Stroke("s1a", "signer1", ())
        sig_b = hw.Stroke("s1b", "signer1", ("x1", "x2"))
        sig_c = hw.Stroke("s1c", "signer1", ("x2",))

        # Signer 2: an underline and a date stroke.
        under = hw.Stroke("s2u", "signer2", ("x1", "x3"))
        date = hw.Stroke("s2d", "signer2", ("x3",))

        # x1: signer2's underline crosses s1b; underline observed on top.
        # x2: signer1 retrace crosses s1b; the retrace (s1c) observed on top.
        # x3: signer2 date stroke crosses underline; date observed on top.
        crossings = [
            hw.Crossing("x1", "s1b", "s2u", "s2u", 4),
            hw.Crossing("x2", "s1b", "s1c", "s1c", 4),
            hw.Crossing("x3", "s2u", "s2d", "s2d", 2),
        ]
        strokes = [sig_a, sig_b, sig_c, under, date]
        # Known pen order: signer 1 finished the first stroke before signer 2
        # even started the underline.
        orders = [hw.EventOrder("s1a", "up", "s2u", "down")]
        return hw.Problem(strokes, crossings, orders)

    def test_analysis_is_feasible_and_reviewable(self):
        problem = self.build()
        solution = hw.analyze(problem)
        verify(problem, solution)
        # 5 strokes x (down, up) + 6 crossing passes = 16 events.
        self.assertEqual(len(solution.timeline), 16)
        self.assertEqual(len(solution.crossing_review()), 3)

    def test_cheapest_trusts_all(self):
        problem = self.build()
        solution = hw.analyze(problem)
        self.assertEqual(solution.total_cost, 0)
        self.assertEqual(solution.deferred, ())
        for verdict in solution.verdicts.values():
            self.assertTrue(verdict.trusted)
            self.assertTrue(verdict.consistent_with_observation)

    def test_writers_never_overlap_themselves(self):
        problem = self.build()
        solution = hw.analyze(problem)
        pos = {e: i for i, e in enumerate(solution.timeline)}
        for writer in ("signer1", "signer2"):
            order = solution.writer_orders[writer]
            for first, second in zip(order, order[1:]):
                self.assertLess(pos[("up", first)], pos[("down", second)])

    def test_two_mark_precedence_all_agree(self):
        problem = self.build()
        # The observed layer at x3 (date on top) fixes the order of the
        # underline's pass and the date's pass; it is trusted at zero cost
        # whenever possible, so all cheapest explanations agree.
        result = hw.optimal_precedence(
            problem,
            hw.Mark.passage("s2u", "x3"),
            hw.Mark.passage("s2d", "x3"),
        )
        self.assertEqual(result.min_cost, 0)
        self.assertEqual(result.relation, "a_before_b")

    def test_two_mark_precedence_both_orders(self):
        problem = self.build()
        # s1c and s2u never cross, so their passes are unordered by any
        # observation; both orders are realisable at the minimum cost.
        result = hw.optimal_precedence(
            problem,
            hw.Mark.passage("s1c", "x2"),
            hw.Mark.passage("s2u", "x3"),
        )
        self.assertEqual(result.relation, "both")
        self.assertTrue(result.all_agree is False)


if __name__ == "__main__":
    unittest.main()
