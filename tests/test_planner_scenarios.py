"""End-to-end planner scenarios: normal cases, boundaries and interleaving.

Every assertion is backed by an actual ``precheck`` execution; expected
numbers are hand-computed from the documented interval rules.
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck, validate_plan
from privacy_precheck.model import PrecheckRequest

import fixtures as fx


class TestBasicAdd(unittest.TestCase):
    def test_aligned_inputs_zero_transform_plan(self):
        res = precheck(fx.basic_add_request())
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        self.assertEqual(plan.cost, 0.0)
        self.assertEqual(plan.transform_count, 0)
        self.assertEqual(len(plan.steps), 3)  # two inputs + one add
        b = plan.output_bounds["sum"]
        self.assertEqual((b.level, b.scale_exp), (3, 10))
        self.assertAlmostEqual(b.value_bound, 3.5)
        self.assertAlmostEqual(b.error_bound, 0.03)
        self.assertEqual(b.error_sources, ("a", "b"))
        # The independent validator agrees.
        self.assertEqual(validate_plan(fx.basic_add_request(), plan), [])

    def test_tight_but_achievable_tolerance(self):
        # E=0.03 exactly; tolerance equal to the bound is accepted (eps only
        # covers float noise).
        res = precheck(fx.basic_add_request(tol=0.03))
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertLessEqual(res.plan.output_bounds["sum"].error_bound, 0.03 + 1e-12)


class TestScaleAlignment(unittest.TestCase):
    def test_add_aligns_scale_with_scale_rule(self):
        # a/b start at exp 10; force an add whose partners differ in exponent
        # by building a mul whose exponent is 16 and an input at exp 12.
        req = fx.request(
            [fx.ct("a", 2, 8, 2.0, 0.001),
             fx.ct("b", 2, 8, 3.0, 0.002),
             fx.ct("c", 2, 12, 1.0, 0.001),
             fx.mul("prod", "a", "b"),
             fx.add("mix", "prod", "c")],
            ["mix"],
            fx.rules(scale=[fx.scale("s16_12", 2, 12, 2.0, from_exp=16)]),
            tolerance={"mix": 0.02},
        )
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        self.assertEqual(plan.transform_count, 1)
        self.assertEqual(plan.cost, 2.0)
        self.assertEqual(plan.rules_used, {"s16_12": 1})
        b = plan.output_bounds["mix"]
        # prod: V=6, E_prop=0.007002, mul rounding at exp16 = 7.6293945e-6
        e_prod = 0.007002 + 0.5 / 2 ** 16
        # scale 16->12 adds rounding 0.5/2^12
        e_after_scale = e_prod + 0.5 / 2 ** 12
        # add with c (E=0.001, V=1): E_mix = e_after_scale + 0.001
        self.assertAlmostEqual(b.error_bound, e_after_scale + 0.001, places=12)
        self.assertEqual((b.level, b.scale_exp), (2, 12))
        self.assertAlmostEqual(b.value_bound, 7.0)


class TestLevelDownOneWay(unittest.TestCase):
    def test_down_rule_aligns_level_and_is_only_direction(self):
        req = fx.request(
            [fx.ct("x", 3, 10, 2.0, 0.005),
             fx.ct("z", 2, 10, 1.0, 0.005),
             fx.add("a", "x", "z")],
            ["a"],
            fx.rules(down=[fx.down("d32", 3, 2, 4.0)]),
            tolerance={"a": 0.05},
        )
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertEqual(plan.transform_count, 1)
        self.assertEqual(plan.cost, 4.0)
        kind = [s.kind for s in plan.steps if s.transform]
        self.assertEqual(kind, ["transform_down"])
        b = plan.output_bounds["a"]
        self.assertEqual((b.level, b.scale_exp), (2, 10))
        self.assertAlmostEqual(b.error_bound, 0.01)

    def test_upward_rule_is_rejected_at_validation(self):
        bad = fx.request(
            [fx.ct("x", 2, 10, 1.0, 0.0), fx.ct("y", 3, 10, 1.0, 0.0),
             fx.add("a", "x", "y")],
            ["a"],
            fx.rules(down=[fx.down("up_bad", 2, 3, 1.0)]),  # to > from
            tolerance={"a": 1.0},
        )
        res = precheck(bad)
        self.assertFalse(res.feasible)
        self.assertEqual(res.failure.reason, "invalid_request")
        self.assertTrue(any("strictly below" in c.detail for c in res.failure.checks))


class TestMulRules(unittest.TestCase):
    def test_exponent_accumulation_and_rounding_at_new_scale(self):
        res = precheck(fx.mul_rounding_request())
        self.assertTrue(res.feasible, msg=res.failure)
        b = res.plan.output_bounds["prod"]
        self.assertEqual((b.level, b.scale_exp), (2, 16))
        self.assertAlmostEqual(b.value_bound, 6.0)
        expected_e = 0.007002 + 0.5 / 2 ** 16
        self.assertAlmostEqual(b.error_bound, expected_e, places=15)
        # No transform needed -> zero cost even though a scale rule exists.
        self.assertEqual(res.plan.cost, 0.0)
        self.assertEqual(res.plan.transform_count, 0)

    def test_mul_exp_delta_and_explicit_map(self):
        req = fx.request(
            [fx.ct("a", 1, 5, 1.0, 0.0), fx.ct("b", 1, 5, 1.0, 0.0),
             fx.mul("m", "a", "b")],
            ["m"],
            fx.rules(mul_exp_delta=3, mul_round_half=None),
            tolerance={"m": 1e-9},
        )
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertEqual(res.plan.output_bounds["m"].scale_exp, 5 + 5 + 3)

        req2 = fx.request(
            [fx.ct("a", 1, 5, 1.0, 0.0), fx.ct("b", 1, 7, 1.0, 0.0),
             fx.mul("m", "a", "b")],
            ["m"],
            fx.rules(mul_exp_map={(5, 7): 20}, mul_round_half=None),
            tolerance={"m": 1e-9},
        )
        res2 = precheck(req2)
        self.assertTrue(res2.feasible, msg=res2.failure)
        self.assertEqual(res2.plan.output_bounds["m"].scale_exp, 20)

    def test_mul_level_modes(self):
        req = fx.request(
            [fx.ct("a", 5, 2, 1.0, 0.0), fx.ct("b", 3, 2, 1.0, 0.0),
             fx.mul("m", "a", "b")],
            ["m"],
            fx.rules(mul_level_mode="left", mul_round_half=None),
            tolerance={"m": 1e-9},
        )
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertEqual(res.plan.output_bounds["m"].level, 5)


class TestSharedReuseAndInterleaving(unittest.TestCase):
    def test_shared_node_different_levels_pays_one_down(self):
        res = precheck(fx.shared_fork_request())
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        # Exactly one transform (3->2 on x), cost 4, serves branch_b.
        self.assertEqual(plan.transform_count, 1)
        self.assertEqual(plan.cost, 4.0)
        self.assertEqual(plan.rules_used, {"d32": 1})
        self.assertEqual(plan.output_bounds["branch_a"].level, 3)
        self.assertEqual(plan.output_bounds["branch_b"].level, 2)
        self.assertAlmostEqual(plan.output_bounds["branch_a"].error_bound, 0.01)
        self.assertAlmostEqual(plan.output_bounds["branch_b"].error_bound, 0.01)
        # The concrete schedule must be a legal interleaving: every consumed
        # instance is live at its step (validator proves the release rule).
        self.assertEqual(validate_plan(fx.shared_fork_request(), plan), [])

    def test_identical_representation_reused_by_two_outputs(self):
        res = precheck(fx.reuse_same_key_request())
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        self.assertEqual(plan.transform_count, 1)
        self.assertEqual(plan.cost, 4.0)
        # Both compute steps consume the SAME transformed x instance id.
        compute_steps = [s for s in plan.steps if s.kind == "compute_add"]
        self.assertEqual(len(compute_steps), 2)
        transformed_x_pid = None
        for s in plan.steps:
            if s.kind == "transform_down":
                # concrete transform consumes the fork id and creates the
                # canonical child pid; the child is the reusable instance.
                transformed_x_pid = s.created[0]
        self.assertIsNotNone(transformed_x_pid)
        for s in compute_steps:
            self.assertIn(transformed_x_pid, s.consumed)
        for out in ("out1", "out2"):
            b = plan.output_bounds[out]
            self.assertEqual((b.level, b.scale_exp), (2, 10))
            self.assertAlmostEqual(b.error_bound, 0.01)

    def test_fork_into_two_different_transform_branches(self):
        res = precheck(fx.fork_branches_request())
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        self.assertEqual(plan.transform_count, 2)
        self.assertEqual(plan.cost, 5.0)  # 4 (down) + 1 (scale)
        self.assertEqual(plan.rules_used, {"d32": 1, "s10_9": 1})
        self.assertEqual(plan.output_bounds["branch_a"].level, 2)
        self.assertEqual(plan.output_bounds["branch_b"].scale_exp, 9)
        # Compiler emits one protective fork per transform edge.
        self.assertEqual(sum(1 for s in plan.steps if s.kind == "fork"), 2)


class TestTenNodeGraph(unittest.TestCase):
    def test_ten_node_three_outputs_optimal_and_fast(self):
        req = fx.ten_node_request()
        t0 = time.perf_counter()
        res = precheck(req)
        elapsed = time.perf_counter() - t0
        self.assertTrue(res.feasible, msg=res.failure)
        plan = res.plan
        self.assertTrue(plan.valid, msg=plan.validation_errors)
        self.assertEqual(len(req.graph.nodes), 10)
        # Hand-derived optimum: a2 alignment path cost 5 (scale 2 + down 3),
        # a3 scale a1 12->10 cost 1, a4 down in4 4->3 cost 3 => total 9,
        # four transform applications.
        self.assertEqual(plan.cost, 9.0)
        self.assertEqual(plan.transform_count, 4)
        self.assertEqual(plan.rules_used.get("d43"), 2)   # a2 path + a4
        self.assertEqual(plan.rules_used.get("s12_10_l4"), 1)
        self.assertEqual(plan.rules_used.get("s24_12_l4",
                         plan.rules_used.get("s24_12_l3")), 1)
        # Exact pointwise bounds hand-computed in the design notes.
        self.assertAlmostEqual(plan.output_bounds["a2"].error_bound,
                               0.010124100114822388, places=12)
        self.assertAlmostEqual(plan.output_bounds["a3"].error_bound,
                               0.00348828125, places=12)
        self.assertAlmostEqual(plan.output_bounds["a4"].error_bound, 0.002, places=12)
        for out in ("a2", "a3", "a4"):
            self.assertLessEqual(
                plan.output_bounds[out].error_bound,
                req.tolerance_for(out) + 1e-12,
            )
        self.assertLess(elapsed, 10.0, msg=f"search took {elapsed:.2f}s")


class TestNoTolerance(unittest.TestCase):
    def test_plan_exists_without_precision_gate(self):
        base = fx.shared_fork_request()
        req = fx.request(
            base.graph.nodes, list(base.graph.outputs), base.rules, tolerance=None
        )
        res = precheck(req)
        self.assertTrue(res.feasible, msg=res.failure)
        self.assertEqual(res.plan.cost, 4.0)
        self.assertTrue(res.plan.valid)


if __name__ == "__main__":
    unittest.main()
