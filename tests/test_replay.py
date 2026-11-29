"""Tests for replay verification and the arbitrary-precision reference."""

import unittest
from fractions import Fraction

from aggmerge.plan import (
    NodePlan,
    Partition,
    Plan,
    plan_group,
)
from aggmerge.replay import (
    ReplayError,
    ZeroWeightReference,
    reference_aggregate,
    replay_group,
    replay_plan,
)


def parts(*pairs):
    return [Partition(s, w, f"p{i}") for i, (s, w) in enumerate(pairs)]


EXAMPLE = [(-117, 6), (114, 8), (115, 117), (-114, 107)]


class ReferenceAggregateTests(unittest.TestCase):
    def test_matches_weighted_merge_definition(self):
        # The aggregate is the ratio of summed numerators to summed weights,
        # NOT the sum of local values.
        p = parts(*EXAMPLE)
        truth = reference_aggregate(p)
        self.assertEqual(truth, Fraction(-1, 119))
        total_sum = sum(q.weighted_sum for q in p)
        total_weight = sum(q.weight for q in p)
        self.assertEqual(truth, Fraction(total_sum, total_weight))
        self.assertNotEqual(truth, sum((q.value for q in p), Fraction(0)))

    def test_reference_ignores_width_entirely(self):
        # Denominators far wider than any budget still aggregate exactly.
        p = parts((1, 10 ** 9), (2, 3 ** 9))
        truth = reference_aggregate(p)
        self.assertEqual(truth, Fraction(3, 10 ** 9 + 3 ** 9))

    def test_zero_weight_reference(self):
        with self.assertRaises(ZeroWeightReference):
            reference_aggregate(parts((1, 3), (2, -3)))

    def test_empty_weight_reference(self):
        with self.assertRaises(ZeroWeightReference):
            reference_aggregate(parts((1, 0), (2, 3)))


class ReplayExampleTests(unittest.TestCase):
    def setUp(self):
        self.parts = parts(*EXAMPLE)
        self.plan = plan_group(self.parts, width_schedule=(8,))

    def test_replay_matches_plan(self):
        result = replay_plan(self.plan, width_schedule=(8,))
        self.assertEqual(result.cost, self.plan.cost)
        self.assertEqual(result.wide_transfers, self.plan.wide_transfers)
        self.assertEqual(result.exact_value, self.plan.target)
        self.assertEqual(result.rounded, self.plan.rounded)
        self.assertEqual(result.exact_value, Fraction(-1, 119))

    def test_replay_node_values_are_exact(self):
        result = replay_plan(self.plan, width_schedule=(8,))
        for node in result.nodes:
            self.assertEqual(Fraction(node.num, node.den),
                             Fraction(node.weighted_sum, node.weight))

    def test_replay_reports_overflow_without_permission(self):
        with self.assertRaises(ReplayError):
            replay_group(self.parts, ((0, 1), (2, 3)), width_schedule=(8,))

    def test_replay_rejects_out_of_range_tree(self):
        with self.assertRaises(ReplayError):
            replay_group(self.parts, (0, 1), width_schedule=(8,))
        with self.assertRaises(ReplayError):
            replay_group(self.parts, ((0, 1), (1, 2)), width_schedule=(8,))
        # A duplicated leaf covers 0..3 but not each partition once.
        with self.assertRaises(ReplayError):
            replay_group(self.parts, ((0, 1), (2, 2)), width_schedule=(8,))

    def test_replay_rejects_root_wide(self):
        # A tree whose root aggregate cannot fit the budget fails even if all
        # internal nodes were authorised.
        p = parts((300, 7), (1, 7))
        with self.assertRaises(ReplayError):
            replay_group(p, (0, 1), width_schedule=(8,), pairings={((0,), (1,)): 1})


class ReplayWideChannelTests(unittest.TestCase):
    def test_wide_node_replayed_and_costed(self):
        p = parts((125, -50), (10, -56), (19, -81))
        pairings = {((1,), (2,)): Fraction(3)}
        plan = plan_group(p, width_schedule=(8,), pairings=pairings)
        result = replay_plan(plan, width_schedule=(8,), pairings=pairings)
        self.assertEqual(result.cost, Fraction(3))
        wide = [n for n in result.nodes if n.channel == "wide"]
        self.assertEqual(len(wide), 1)
        self.assertEqual(wide[0].leaves, (1, 2))
        self.assertEqual(wide[0].cost, Fraction(3))

    def test_replay_detects_cost_mismatch(self):
        p = parts((125, -50), (10, -56), (19, -81))
        pairings = {((1,), (2,)): 3}
        plan = plan_group(p, width_schedule=(8,), pairings=pairings)
        # Re-deriving with a different wide cost and comparing to the plan
        # must fail rather than silently accept the new price.
        with self.assertRaises(ReplayError):
            replay_plan(plan, width_schedule=(8,), pairings={((1,), (2,)): 99})

    def test_replay_detects_missing_wide_permission(self):
        p = parts((125, -50), (10, -56), (19, -81))
        plan = plan_group(p, width_schedule=(8,), pairings={((1,), (2,)): 3})
        with self.assertRaises(ReplayError):
            replay_group(p, plan.tree, width_schedule=(8,), pairings={})


class ReplayTamperTests(unittest.TestCase):
    """A corrupted plan must be rejected by replay, not trusted."""

    def test_corrupt_node_value_detected(self):
        p = parts(*EXAMPLE)
        plan = plan_group(p, width_schedule=(8,))
        # Tamper with one intermediate node's numerator.
        target_index = next(
            i for i, node in enumerate(plan.nodes) if not node.is_leaf
        )
        bad = plan.nodes[target_index]
        plan.nodes[target_index] = NodePlan(
            leaves=bad.leaves,
            weighted_sum=bad.weighted_sum,
            weight=bad.weight,
            num=bad.num + 1,
            den=bad.den,
            width=bad.width,
            budget=bad.budget,
            depth=bad.depth,
            is_leaf=bad.is_leaf,
            channel=bad.channel,
        )
        with self.assertRaises(ReplayError):
            replay_plan(plan, width_schedule=(8,))

    def test_corrupt_cost_detected(self):
        p = parts((125, -50), (10, -56), (19, -81))
        pairings = {((1,), (2,)): 3}
        plan = plan_group(p, width_schedule=(8,), pairings=pairings)
        plan.cost = Fraction(4)
        with self.assertRaises(ReplayError):
            replay_plan(plan, width_schedule=(8,), pairings=pairings)

    def test_corrupt_rounded_detected(self):
        p = parts(*EXAMPLE)
        plan = plan_group(p, width_schedule=(8,), quantum=Fraction(1, 10000))
        plan.rounded = Fraction(0)
        with self.assertRaises(ReplayError):
            replay_plan(plan, width_schedule=(8,))


class ReplayInferredScheduleTests(unittest.TestCase):
    def test_replay_plan_without_schedule(self):
        p = parts(*EXAMPLE)
        plan = plan_group(p, width_schedule=(8,))
        # No schedule passed: replay reconstructs it from the plan's budgets.
        result = replay_plan(plan)
        self.assertEqual(result.exact_value, Fraction(-1, 119))

    def test_replay_rejects_empty_partitions(self):
        with self.assertRaises(ReplayError):
            replay_group([], 0, width_schedule=(8,))

    def test_replay_rejects_zero_total_weight(self):
        p = parts((1, 3), (2, -3))
        with self.assertRaises(ReplayError):
            replay_group(p, (0, 1), width_schedule=(8,))

    def test_replay_rejects_empty_weight_partition(self):
        p = parts((1, 0), (2, 3))
        with self.assertRaises(ReplayError):
            replay_group(p, (0, 1), width_schedule=(8,))

    def test_replay_rejects_width_zero(self):
        p = parts((1, 2), (1, 3))
        with self.assertRaises(ReplayError):
            replay_group(p, (0, 1), width_schedule=(0,))


if __name__ == "__main__":
    unittest.main()
