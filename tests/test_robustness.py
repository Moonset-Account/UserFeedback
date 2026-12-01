"""Robustness boundary tests: rule shapes that can create transform cycles or
converging paths must still terminate quickly and remain exact."""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck

import fixtures as fx


class TestRuleGraphRobustness(unittest.TestCase):
    def test_unconstrained_scale_rule_self_loop_does_not_explode(self):
        # from_exp=None makes the rule applicable at every exponent; after the
        # first 10->9 hop it is a non-improving self-loop (rounding adds error,
        # cost positive). The dominance pruning must collapse redundant loops.
        req = fx.request(
            [fx.ct("a", 3, 10, 2.0, 0.01),
             fx.ct("b", 3, 10, 1.5, 0.02),
             fx.add("sum", "a", "b")],
            ["sum"],
            fx.rules(
                down=[fx.down("d32", 3, 2, 5.0)],
                scale=[fx.scale("s_any_9", 3, 9, 1.0, from_exp=None,
                                round_half=0.5)],
            ),
            tolerance={"sum": 0.001},
        )
        t0 = time.perf_counter()
        res = precheck(req)
        elapsed = time.perf_counter() - t0
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "precision_exceeded")
        self.assertLess(res.expansions, 5000, msg=f"expansions={res.expansions}")
        self.assertLess(elapsed, 5.0, msg=f"took {elapsed:.2f}s")

    def test_zero_cost_rules_do_not_loop_forever(self):
        req = fx.request(
            [fx.ct("x", 3, 10, 1.0, 0.0),
             fx.ct("y", 3, 10, 1.0, 0.0),
             fx.add("a", "x", "y")],
            ["a"],
            fx.rules(
                down=[fx.down("d32", 3, 2, 0.0)],
                scale=[fx.scale("s10_10", 3, 10, 0.0, from_exp=10,
                                round_half=None)],
            ),
            tolerance={"a": 1e-12},
            max_chain=10,
        )
        t0 = time.perf_counter()
        res = precheck(req)
        elapsed = time.perf_counter() - t0
        self.assertTrue(res.feasible, msg=res.failure)
        # Already aligned at cost 0; the trivial plan is optimal.
        self.assertEqual(res.plan.cost, 0.0)
        self.assertEqual(res.plan.transform_count, 0)
        self.assertLess(elapsed, 5.0)

    def test_converging_paths_share_representation(self):
        # Two different rule sequences reach the same (level, exp) coordinate;
        # the cheaper/cleaner shared profile must not be duplicated into extra
        # cost for a single-output alignment.
        req = fx.request(
            [fx.ct("x", 3, 10, 2.0, 0.0),
             fx.ct("z", 2, 9, 1.0, 0.0),
             fx.add("a", "x", "z")],
            ["a"],
            fx.rules(
                down=[fx.down("d32", 3, 2, 4.0)],
                scale=[fx.scale("s10_9", 3, 9, 1.0, from_exp=10,
                                round_half=0.0)],
            ),
            tolerance={"a": 1.0},
        )
        # x can reach (2,9) either via scale-then-down (1+4=5, 2 transforms)
        # or ... down gives (2,10) where no scale rule exists at level 2, so
        # the only alignment with z=(2,9) is scale then down.
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertEqual(res.plan.cost, 5.0)
        self.assertEqual(res.plan.transform_count, 2)
        self.assertTrue(res.plan.valid)


if __name__ == "__main__":
    unittest.main()
