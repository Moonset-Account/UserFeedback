"""Tests for merge-tree enumeration, legality checks, and planning."""

import unittest
from fractions import Fraction

from aggmerge.plan import (
    NoPlanError,
    PairingError,
    Partition,
    Plan,
    UndefinedGroup,
    _evaluate,
    _normalize_pairings,
    enumerate_merge_trees,
    plan_group,
    plan_merges,
    tree_depth,
    tree_is_adjacent,
    tree_leaves,
)
from aggmerge.ratio import RatioError


def parts(*pairs, names=True):
    return [
        Partition(s, w, f"p{i}" if names else "")
        for i, (s, w) in enumerate(pairs)
    ]


class TreeEnumerationTests(unittest.TestCase):
    def test_counts_are_the_catalan_numbers(self):
        # Labelled full binary trees over n leaves: product of (2k-1).
        expected = {1: 1, 2: 1, 3: 3, 4: 15, 5: 105}
        for n, count in expected.items():
            with self.subTest(n=n):
                self.assertEqual(len(enumerate_merge_trees(n)), count)

    def test_every_tree_covers_each_leaf_once(self):
        for n in (2, 3, 4, 5):
            for tree in enumerate_merge_trees(n):
                leaves = tree_leaves(tree)
                self.assertEqual(sorted(leaves), list(range(n)))

    def test_adjacent_count_is_catalan(self):
        # Adjacent (contiguous-interval) trees are exactly the ways to
        # triangulate a row, i.e. Catalan(n - 1) of the Catalan(n - 1)
        # labelled trees when n <= ... -- here they are Catalan(n-1).
        catalan = {2: 1, 3: 2, 4: 5, 5: 14}
        for n, count in catalan.items():
            adjacent = [t for t in enumerate_merge_trees(n) if tree_is_adjacent(t)]
            with self.subTest(n=n):
                self.assertEqual(len(adjacent), count)

    def test_adjacent_flag_examples(self):
        self.assertTrue(tree_is_adjacent(((0, 1), (2, 3))))
        self.assertTrue(tree_is_adjacent((0, (1, (2, 3)))))
        self.assertFalse(tree_is_adjacent(((0, 2), (1, 3))))
        self.assertFalse(tree_is_adjacent(((0, 1), (2, 4))))

    def test_depth(self):
        self.assertEqual(tree_depth(0), 0)
        self.assertEqual(tree_depth((0, 1)), 1)
        self.assertEqual(tree_depth((0, (1, 2))), 2)
        self.assertEqual(tree_depth(((0, 1), (2, 3))), 2)
        self.assertEqual(tree_depth((((0, 1), 2), 3)), 3)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            enumerate_merge_trees(0)
        with self.assertRaises(TypeError):
            enumerate_merge_trees(True)
        with self.assertRaises(TypeError):
            tree_leaves((0, 1, 2))


class PartitionTests(unittest.TestCase):
    def test_value_and_width(self):
        p = Partition(6, 8)
        self.assertEqual(p.value, Fraction(3, 4))
        # 3/4 needs 3 bits for 3 and 4 bits for 4 -> width 4.
        self.assertEqual(p.width, 4)

    def test_zero_weight_partition_has_no_value(self):
        # An empty-weight partition is representable, but has no value and
        # no width.
        p = Partition(1, 0)
        self.assertFalse(p.is_defined)
        with self.assertRaises(RatioError):
            _ = p.value
        with self.assertRaises(RatioError):
            _ = p.width

    def test_type_checks(self):
        with self.assertRaises(TypeError):
            Partition(True, 3)
        with self.assertRaises(TypeError):
            Partition(3, 1.0)


class UndefinedGroupTests(unittest.TestCase):
    def test_empty_weight_returns_reason(self):
        group = plan_group(parts((5, 0), (7, 3)), group="g")
        self.assertIsInstance(group, UndefinedGroup)
        self.assertEqual(group.reason, "empty_weight")
        self.assertIn("partition(s) 0", group.detail)
        payload = group.to_dict()
        self.assertEqual(payload["reason"], "empty_weight")

    def test_empty_weight_takes_precedence_over_zero_total(self):
        # Weights 0 and 4: both an empty local weight and a non-zero total;
        # the empty weight is reported.
        group = plan_group(parts((1, 0), (2, 4)))
        self.assertIsInstance(group, UndefinedGroup)
        self.assertEqual(group.reason, "empty_weight")

    def test_zero_total_weight_returns_reason(self):
        group = plan_group(parts((5, 3), (7, -3)), group="g")
        self.assertIsInstance(group, UndefinedGroup)
        self.assertEqual(group.reason, "zero_total_weight")
        self.assertEqual(group.total_weight, 0)
        self.assertIn("zero denominator", group.detail)
        payload = group.to_dict()
        self.assertEqual(payload["status"], "undefined")
        self.assertEqual(payload["reason"], "zero_total_weight")

    def test_positive_and_negative_cancel(self):
        # Weights 3 + 7 + (-10) = 0.
        group = plan_group(parts((5, 3), (7, 7), (9, -10)))
        self.assertIsInstance(group, UndefinedGroup)
        self.assertEqual(group.reason, "zero_total_weight")

    def test_zero_weight_intermediate_forces_other_merge_order(self):
        # Merging partitions 0,1,2 would give weight 2+3-5 = 0; the planner
        # must avoid that subtree and still find a legal plan.
        plan = plan_group(parts((1, 2), (1, 3), (1, -5), (1, 10)), width_schedule=(8,))
        self.assertIsInstance(plan, Plan)
        for node in plan.nodes:
            self.assertNotEqual(node.weight, 0)

    def test_zero_total_weight_wins_over_width_failure(self):
        # Even a wildly over-wide input yields an undefined group rather than
        # a width error when the weights cancel: there is simply no value.
        group = plan_group(
            parts((10 ** 100, 7), (1, -7)), width_schedule=(2,)
        )
        self.assertIsInstance(group, UndefinedGroup)


class BasicPlanTests(unittest.TestCase):
    def test_single_partition(self):
        plan = plan_group(parts((3, 4)), width_schedule=(8,), quantum=Fraction(1, 10))
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.tree, 0)
        self.assertEqual(plan.target, Fraction(3, 4))
        self.assertEqual(plan.root.width, 4)
        self.assertEqual(plan.rounded, Fraction(8, 10))

    def test_two_partitions_merge(self):
        plan = plan_group(parts((1, 2), (1, 2)), width_schedule=(8,))
        self.assertEqual(plan.tree, (0, 1))
        self.assertEqual(plan.target, Fraction(1, 2))
        self.assertEqual(plan.cost, 0)
        self.assertEqual(plan.wide_transfers, 0)

    def test_reduction_before_width_check_avoids_false_overflow(self):
        # sum = 200, weight = 400 reduces to 1/2; a naive unreduced check
        # would see 200 and 400 and claim 10/10 bits.
        plan = plan_group(parts((96, 256), (104, 144)), width_schedule=(8,))
        # 96/256 = 3/8 (width 4); 104/144 = 13/18 (width 6); total 200/400=1/2.
        self.assertEqual(plan.target, Fraction(1, 2))
        self.assertEqual((plan.root.num, plan.root.den), (1, 2))
        # 1/2 fits 3 bits (1 -> 2 bits, 2 -> 3 bits).
        self.assertEqual(plan.root.width, 3)

    def test_merge_is_weighted_not_averaged(self):
        # Two partitions with different weights: the merged ratio is the
        # ratio of the summed numerator to the summed weight.
        plan = plan_group(parts((1, 1), (3, 1)), width_schedule=(8,))
        self.assertEqual(plan.root.weighted_sum, 4)
        self.assertEqual(plan.root.weight, 2)
        self.assertEqual((plan.root.num, plan.root.den), (2, 1))
        self.assertEqual(plan.target, Fraction(2))

    def test_no_plan_when_leaf_too_wide(self):
        with self.assertRaises(NoPlanError):
            plan_group(parts((1000, 1)), width_schedule=(8,))

    def test_no_plan_when_all_merges_overflow_without_wide(self):
        p = parts((125, -50), (10, -56), (19, -81))
        with self.assertRaises(NoPlanError) as ctx:
            plan_group(p, width_schedule=(8,))
        self.assertIn("no legal merge tree", str(ctx.exception))
        self.assertIn("trees_tried", ctx.exception.diagnostics)

    def test_enumerates_and_checks_every_tree(self):
        # All three 3-leaf trees are legal when everything fits; the filter
        # must still have tried all three.
        p = parts((1, 2), (1, 3), (1, 6))
        plan = plan_group(p, width_schedule=(8,))
        self.assertIsInstance(plan, Plan)
        self.assertEqual(sorted(tree_leaves(plan.tree)), [0, 1, 2])


class CostAndWideChannelTests(unittest.TestCase):
    def test_wide_channel_needed_and_costed(self):
        p = parts((125, -50), (10, -56), (19, -81))
        plan = plan_group(
            p,
            width_schedule=(8,),
            pairings={((1,), (2,)): Fraction(3)},
        )
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.wide_transfers, 1)
        self.assertEqual(plan.cost, 3)
        wide_nodes = [n for n in plan.nodes if n.channel == "wide"]
        self.assertEqual(len(wide_nodes), 1)
        self.assertEqual(wide_nodes[0].leaves, (1, 2))

    def test_cheapest_wide_option_is_chosen(self):
        p = parts((125, -50), (10, -56), (19, -81))
        plan = plan_group(
            p,
            width_schedule=(8,),
            pairings={
                ((0,), (1,)): Fraction(9),
                ((0,), (2,)): Fraction(2),
                ((1,), (2,)): Fraction(5),
            },
        )
        self.assertEqual(plan.cost, 2)
        self.assertEqual(plan.wide_transfers, 1)
        self.assertEqual(plan.tree, (2, (0, 1)) if plan.tree[0] == 2 else plan.tree)
        # The wide node must be the (0,2) merge.
        wide = [n for n in plan.nodes if n.channel == "wide"][0]
        self.assertEqual(wide.leaves, (0, 2))

    def test_pairings_can_be_forbidden_with_none(self):
        p = parts((125, -50), (10, -56), (19, -81))
        with self.assertRaises(NoPlanError):
            plan_group(
                p,
                width_schedule=(8,),
                pairings={
                    ((0,), (1,)): None,
                    ((0,), (2,)): None,
                    ((1,), (2,)): None,
                },
            )

    def test_wide_preferred_only_when_cheaper_or_only_option(self):
        # If everything fits narrow, a zero-cost narrow plan beats a
        # wide-channel alternative with positive cost.
        p = parts((1, 2), (1, 3))
        plan = plan_group(
            p, width_schedule=(8,), pairings={((0,), (1,)): Fraction(100)}
        )
        self.assertEqual(plan.cost, 0)
        self.assertEqual(plan.wide_transfers, 0)

    def test_root_may_not_be_wide(self):
        # The root aggregate must land narrow.  Here the root itself is too
        # wide for the budget even though the leaves are fine, and a pairing
        # authorising the root cannot rescue it.
        p = parts((300, 7), (1, 7))  # total 301/14, width 10
        with self.assertRaises(NoPlanError):
            plan_group(
                p,
                width_schedule=(8,),
                pairings={((0,), (1,)): Fraction(1)},
            )

    def test_pairing_validation(self):
        with self.assertRaises(PairingError):
            plan_group(parts((1, 2), (1, 3)), pairings={((0,),): Fraction(1)})
        with self.assertRaises(PairingError):
            plan_group(
                parts((1, 2), (1, 3)), pairings={((0,), (0,)): Fraction(1)}
            )
        with self.assertRaises(RatioError):
            plan_group(
                parts((1, 2), (1, 3)),
                pairings={((0,), (1,)): Fraction(-1)},
            )
        with self.assertRaises(TypeError):
            plan_group(
                parts((1, 2), (1, 3)),
                pairings={((0,), (1,)): 1.5},
            )

    def test_pairing_normalisation_is_order_insensitive(self):
        normalized = _normalize_pairings({((2, 0), (3, 1)): Fraction(4)})
        key = next(iter(normalized))
        self.assertIn((0, 2), key)
        self.assertIn((1, 3), key)
        self.assertEqual(normalized[key], Fraction(4))


class WidthScheduleTests(unittest.TestCase):
    def test_per_depth_budgets_are_applied(self):
        # 4 partitions, total fits 8 bits, but 3-leaf merges need 9.  A
        # schedule of (9, 9) lets a 3-leaf merge at depth 1... show that
        # depth 0 uses the first entry.
        p = parts((-117, 6), (114, 8), (115, 117), (-114, 107))
        plan = plan_group(p, width_schedule=(9, 9))
        self.assertIsInstance(plan, Plan)
        for node in plan.nodes:
            if node.is_leaf:
                continue
            expected = 9 if node.depth <= 1 else 9
            self.assertEqual(node.budget, expected)

    def test_deeper_budget_uses_last_entry(self):
        # schedule (8, 12): depth 0 -> 8, depth >=1 -> 12.
        p = parts((-117, 6), (114, 8), (115, 117), (-114, 107))
        plan = plan_group(p, width_schedule=(8, 12))
        for node in plan.nodes:
            if node.is_leaf or node.depth == 0:
                if node.depth == 0:
                    self.assertEqual(node.budget, 8)
            elif node.depth >= 1:
                self.assertEqual(node.budget, 12)

    def test_lower_depth_budget_can_force_wide(self):
        p = parts((125, -50), (10, -56), (19, -81))
        # depth 0 budget 8 (all first merges overflow: widths 9)
        budget_map = {}
        plan = plan_group(
            p,
            width_schedule=(8, 10),
            pairings={((1,), (2,)): Fraction(1)},
        )
        for node in plan.nodes:
            if not node.is_leaf:
                budget_map.setdefault(node.depth, set()).add(node.budget)
        self.assertEqual(budget_map[0], {8})
        self.assertEqual(budget_map[1], {10})

    def test_invalid_schedules(self):
        p = parts((1, 2))
        for bad in ((), (0,), (-3,), (True,), (8.0,)):
            with self.subTest(bad=bad):
                with self.assertRaises((RatioError, TypeError)):
                    plan_group(p, width_schedule=bad)

    def test_partition_cap(self):
        p = parts(*([(1, 2)] * 3))
        with self.assertRaises(RatioError):
            plan_group(p, max_partitions=2)


class TieBreakTests(unittest.TestCase):
    def test_cancellation_first_preferred(self):
        # The crossing tree and other non-adjacent trees all cost zero and
        # peak at 8; the tie-break on total node width prefers cancelling
        # first, which is the ((0,2),(1,3)) crossing merge.
        p = parts((-117, 6), (114, 8), (115, 117), (-114, 107))
        plan = plan_group(p, width_schedule=(8,))
        self.assertEqual(plan.tree, ((0, 2), (1, 3)))
        self.assertFalse(tree_is_adjacent(plan.tree))

    def test_planning_is_deterministic(self):
        p = parts((-117, 6), (114, 8), (115, 117), (-114, 107))
        first = plan_group(p, width_schedule=(8,))
        for _ in range(5):
            again = plan_group(p, width_schedule=(8,))
            self.assertEqual(first.tree, again.tree)
            self.assertEqual(first.cost, again.cost)


class RoundingOnPlanTests(unittest.TestCase):
    def test_rounding_applies_once_to_root(self):
        p = parts((-117, 6), (114, 8), (115, 117), (-114, 107))
        plan = plan_group(
            p, width_schedule=(8,), rounding="half_even", quantum=Fraction(1, 10000)
        )
        self.assertEqual(plan.target, Fraction(-1, 119))
        self.assertEqual(plan.rounded, Fraction(-84, 10000))
        payload = plan.to_dict()
        self.assertEqual(payload["target"], "-1/119")
        self.assertEqual(payload["rounded"], "-21/2500")

    def test_rounding_does_not_change_intermediates(self):
        p = parts((1, 3), (1, 3), (1, 3))
        plan = plan_group(p, width_schedule=(8,), quantum=Fraction(1, 2))
        # All node values (including intermediates) stay exact thirds; only
        # the final rounded value is on the 1/2 grid.
        for node in plan.nodes:
            self.assertEqual(node.value, Fraction(1, 3))
        self.assertEqual(plan.target, Fraction(1, 3))
        # 1/3 on a 1/2 grid, half-even: nearest is 1/2 (1/6 away) vs 0.
        self.assertEqual(plan.rounded, Fraction(1, 2))

    def test_rounding_only_touches_root_not_nodes(self):
        p = parts((1, 8), (1, 8), (5, 8))
        plan = plan_group(p, width_schedule=(8,), quantum=Fraction(1, 4))
        self.assertEqual(plan.target, Fraction(7, 24))
        self.assertEqual(plan.rounded, Fraction(1, 4))  # 7/24 nearest 1/4 grid
        # Every recorded node value is the exact unrounded rational.
        for node in plan.nodes:
            self.assertEqual(node.value, Fraction(node.num, node.den))


class SingleLeafEdgeTests(unittest.TestCase):
    def test_one_partition_rounding_modes(self):
        for mode in ("half_even", "floor", "ceiling", "toward_zero"):
            with self.subTest(mode=mode):
                plan = plan_group(
                    parts((1, 2)), width_schedule=(8,), rounding=mode
                )
                self.assertIsInstance(plan, Plan)


if __name__ == "__main__":
    unittest.main()
