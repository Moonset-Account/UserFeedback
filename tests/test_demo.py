"""Tests for the demonstration's teaching example and report.

The example must show that every *adjacent* (neighbourhood) merge tree
overflows the 8-bit narrow field, while a cancellation-first merge order stays
narrow throughout, and that the result equals the arbitrary-precision
row-by-row aggregate.
"""

import unittest
from fractions import Fraction

from aggmerge.demo import (
    CANCELLATION_EXAMPLE,
    NARROW_WIDTH,
    adjacent_widths,
    build_example,
    demonstrate,
    node_widths,
    render_report,
)
from aggmerge.plan import (
    Partition,
    Plan,
    enumerate_merge_trees,
    plan_group,
    tree_is_adjacent,
)


class ExampleShapeTests(unittest.TestCase):
    def test_example_constants(self):
        self.assertEqual(CANCELLATION_EXAMPLE["sums"], (-117, 114, 115, -114))
        self.assertEqual(CANCELLATION_EXAMPLE["weights"], (6, 8, 117, 107))
        self.assertEqual(CANCELLATION_EXAMPLE["expected"], "-1/119")

    def test_local_values_fit_narrow(self):
        parts = build_example()
        self.assertEqual(len(parts), 4)
        for part in parts:
            self.assertLessEqual(part.width, NARROW_WIDTH)
        self.assertEqual(
            [str(p.value) for p in parts], ["-39/2", "57/4", "115/117", "-114/107"]
        )

    def test_total_weight_non_zero(self):
        parts = build_example()
        self.assertEqual(sum(p.weight for p in parts), 238)


class AdjacentOverflowTests(unittest.TestCase):
    def test_every_adjacent_tree_overflows(self):
        parts = build_example()
        widths = adjacent_widths(parts)
        self.assertEqual(len(widths), 5)  # Catalan(3) = 5 adjacent trees
        for tree, peak in widths.items():
            self.assertTrue(tree_is_adjacent(tree))
            with self.subTest(tree=tree):
                self.assertGreater(peak, NARROW_WIDTH)

    def test_each_overflow_is_a_denominator_effect(self):
        parts = build_example()
        wide_nodes = set()
        for tree in enumerate_merge_trees(4):
            if not tree_is_adjacent(tree):
                continue
            for leaves, width in node_widths(parts, tree).items():
                if width > NARROW_WIDTH:
                    wide_nodes.add(leaves)
        # Representatives of each style of overflow.
        self.assertIn((2, 3), wide_nodes)       # 1/224
        self.assertIn((1, 2), wide_nodes)       # 229/125
        self.assertIn((1, 2, 3), wide_nodes)    # 115/232

    def test_adjacent_overflows_are_not_reduced_away(self):
        # The wide ratios are already coprime; reduction cannot rescue them.
        parts = build_example()
        for leaves, width in node_widths(parts, ((0, 1), (2, 3))).items():
            if width > NARROW_WIDTH:
                s = sum(parts[i].weighted_sum for i in leaves)
                w = sum(parts[i].weight for i in leaves)
                from math import gcd

                self.assertEqual(gcd(abs(s), abs(w)), 1)


class CancellationFirstTests(unittest.TestCase):
    def test_crossing_tree_stays_narrow(self):
        parts = build_example()
        widths = node_widths(parts, ((0, 2), (1, 3)))
        self.assertEqual(widths, {(0, 2): 8, (1, 3): 2, (0, 2, 1, 3): 8})
        for width in widths.values():
            self.assertLessEqual(width, NARROW_WIDTH)

    def test_one_branch_cancels_to_zero(self):
        parts = build_example()
        # (1,3): (114 + -114) / (8 + 107) = 0/115 -> exactly zero.
        s = parts[1].weighted_sum + parts[3].weighted_sum
        w = parts[1].weight + parts[3].weight
        self.assertEqual((s, w), (0, 115))

    def test_planner_finds_a_non_adjacent_plan(self):
        parts = build_example()
        plan = plan_group(parts, width_schedule=(NARROW_WIDTH,))
        self.assertIsInstance(plan, Plan)
        self.assertFalse(tree_is_adjacent(plan.tree))
        self.assertEqual(plan.cost, 0)
        self.assertEqual(plan.wide_transfers, 0)
        self.assertLessEqual(plan.peak_width, NARROW_WIDTH)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.report = demonstrate()

    def test_matches_arbitrary_precision_reference(self):
        self.assertEqual(self.report["exact_value"], "-1/119")
        self.assertEqual(self.report["reference_value"], "-1/119")
        self.assertTrue(self.report["matches_reference"])

    def test_rounded_value_is_one_final_step(self):
        self.assertEqual(self.report["quantum"], "1/10000")
        self.assertEqual(self.report["rounding"], "half_even")
        self.assertEqual(self.report["rounded"], "-21/2500")
        self.assertEqual(
            Fraction(-21, 2500),
            Fraction(-84, 10000),
        )

    def test_all_adjacent_trees_flagged_as_overflow(self):
        self.assertTrue(self.report["all_adjacent_overflow"])
        self.assertEqual(len(self.report["adjacent_overflows"]), 5)

    def test_tree_verdicts_agree_with_adjacency(self):
        legal = [v for v in self.report["tree_verdicts"] if v["verdict"] == "legal"]
        self.assertTrue(legal)
        for verdict in self.report["tree_verdicts"]:
            if verdict["adjacent"]:
                self.assertEqual(verdict["verdict"], "rejected")
        for verdict in legal:
            self.assertFalse(verdict["adjacent"])

    def test_crossing_tree_reported(self):
        self.assertEqual(self.report["crossing_tree"], "((0,2),(1,3))")
        self.assertEqual(
            self.report["crossing_widths"]["(1,3)"],
            {"value": "0", "width": 2},
        )

    def test_render_report_contains_key_lines(self):
        text = render_report(self.report)
        self.assertIn("all adjacent trees overflow: True", text)
        self.assertIn("exact aggregate -1/119", text)
        self.assertIn("rounded to 1/10000 by half_even: -21/2500", text)


if __name__ == "__main__":
    unittest.main()
