"""交错与物理块唯一归属测试。

- 交错场景：D_A 局部有两个序列，其中一个与 D_B 争抢同一块；
  全局回溯借助“同一物理块只可归属一次”把 D_A 确定到跨页替代落点。
- 不可消解争抢：两项声明只能用同一块 → feasible=False 且有诊断。
- 文本不匹配、引用注释不一致两类无解诊断。
"""

import unittest

from evidence_compare import compare
from evidence_compare.factory import (
    interleaving_scenario,
    reference_mismatch_scenario,
    text_mismatch_scenario,
    unresolvable_contention_scenario,
)


class InterleavingUniquenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = interleaving_scenario()
        cls.report = compare(cls.scenario)

    def test_unique_global_solution(self):
        self.assertTrue(self.report.feasible, self.report.diagnostics)
        self.assertTrue(self.report.complete)
        self.assertEqual(self.report.solution_count, 1)

    def test_da_forced_to_cross_page_alternative_by_uniqueness(self):
        da = next(a for a in self.report.determined if a.declaration_id == "D_A")
        # 若不做全局互斥，D_A 的首选是第1页框 PA1 + shared-x；
        # 由于 shared-x 被 D_B 唯一序列占用，只能走跨页替代序列。
        self.assertEqual(da.block_ids, ("pre-a2", "shared-y"))
        self.assertEqual(da.body_edge_ids, ("e-alt-da",))
        self.assertEqual((da.primary.page, da.primary.column, da.primary.box), (2, 1, "PA2"))
        self.assertEqual(da.primary.block_id, "pre-a2")
        self.assertEqual(
            [(loc.page, loc.box) for loc in da.span], [(2, "PA2"), (3, "Y0")]
        )
        self.assertEqual(da.reconstructed_text, "甲方前置：共有条款内容。")

    def test_db_keeps_contended_block(self):
        db = next(a for a in self.report.determined if a.declaration_id == "D_B")
        self.assertEqual(db.block_ids, ("shared-x", "b-only-z"))
        self.assertEqual((db.primary.page, db.primary.box), (1, "X0"))
        self.assertEqual(
            [(loc.page, loc.box) for loc in db.span], [(1, "X0"), (1, "Z0")]
        )
        self.assertEqual(db.reconstructed_text, "共有条款内容。乙方专项说明。")

    def test_no_physical_block_double_assigned(self):
        all_blocks = []
        for attr in self.report.determined:
            all_blocks.extend(attr.block_ids)
        self.assertEqual(len(all_blocks), len(set(all_blocks)))
        self.assertEqual(set(all_blocks), {"pre-a2", "shared-y", "shared-x", "b-only-z"})

    def test_report_has_no_ambiguous(self):
        self.assertEqual(self.report.ambiguous, ())


class UnresolvableContentionTests(unittest.TestCase):
    def test_two_declarations_one_block_is_infeasible_with_contention_diagnostic(self):
        report = compare(unresolvable_contention_scenario())
        self.assertFalse(report.feasible)
        self.assertEqual(report.solution_count, 0)
        self.assertTrue(report.complete)
        joined = " ".join(report.diagnostics)
        self.assertIn("only-x", joined)
        self.assertIn("只归属一次", joined)
        # 诊断应带物理定位。
        self.assertIn("框X0", joined)


class TextMismatchTests(unittest.TestCase):
    def test_unverbatim_text_gives_infeasible_and_prefix_diagnostic(self):
        report = compare(text_mismatch_scenario())
        self.assertFalse(report.feasible)
        self.assertEqual(report.determined, ())
        self.assertEqual(report.ambiguous, ())
        joined = " ".join(report.diagnostics)
        self.assertIn("D1", joined)
        self.assertIn("逐字还原", joined)


class ReferenceMismatchTests(unittest.TestCase):
    def test_anchor_note_that_disagrees_with_declaration_references_is_rejected(self):
        report = compare(reference_mismatch_scenario())
        self.assertFalse(report.feasible)
        joined = " ".join(report.diagnostics)
        self.assertIn("N_DECLARED", joined)
        self.assertIn("N_PHYSICAL", joined)
        self.assertIn("引用", joined)


if __name__ == "__main__":
    unittest.main()
