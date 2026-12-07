"""验收 API：报告字段、成本复算、计划篡改检测与 JSON 可序列化。"""

import dataclasses
import json
import unittest
from fractions import Fraction

from noise_table import (
    Leaf,
    Node,
    accept_plan,
    build_plan,
    make_spec,
    verify_tree,
)


class TestAcceptanceReport(unittest.TestCase):
    def test_valid_plan_accepted_with_exact_category_report(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        plan = build_plan(spec, method="exact")
        report = accept_plan(plan)
        self.assertTrue(report.accepted, report.summary())
        self.assertTrue(report.structural_ok)
        self.assertTrue(report.depth_ok)
        self.assertTrue(report.kraft_ok)
        self.assertTrue(report.acceptance_positive)
        self.assertTrue(report.no_unknown_labels)
        self.assertTrue(report.errors_satisfied)
        self.assertTrue(report.cost_matches_plan)
        self.assertEqual(len(report.categories), 2)
        self.assertEqual(report.categories[0].actual, Fraction(1, 7))
        self.assertEqual(report.categories[0].absolute_error, Fraction(0))
        # 报告可整体 JSON 序列化
        text = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn("1/7", text)

    def test_accept_bare_tree_with_spec(self):
        spec = make_spec(counts=[1, 1], max_depth=1, tolerances="0")
        tree = Node(Leaf.category(0), Leaf.category(1))
        report = verify_tree(tree, spec)
        self.assertTrue(report.accepted)
        # 顶层 accept 分发
        from noise_table import accept
        self.assertTrue(accept(tree, spec).accepted)
        self.assertTrue(accept(build_plan(spec)).accepted)

    def test_tampered_declared_cost_detected(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0")
        plan = build_plan(spec, method="exact")
        bad = dataclasses.replace(plan, cost=Fraction(999, 1))
        report = accept_plan(bad)
        self.assertFalse(report.accepted)
        self.assertFalse(report.cost_matches_plan)
        self.assertTrue(any("不一致" in s for s in report.issues))

    def test_report_summary_contains_each_category(self):
        spec = make_spec(counts=[1, 6], max_depth=3, tolerances="0.01")
        plan = build_plan(spec)
        summary = accept_plan(plan).summary()
        self.assertIn("cat=0", summary)
        self.assertIn("cat=1", summary)
        self.assertIn("OK", summary)

    def test_infeasible_construction_raises(self):
        spec = make_spec(
            targets=[Fraction(1, 100000), Fraction(99999, 100000)],
            max_depth=3,
            tolerances="1e-12",
        )
        with self.assertRaises(Exception):
            build_plan(spec)


if __name__ == "__main__":
    unittest.main()
