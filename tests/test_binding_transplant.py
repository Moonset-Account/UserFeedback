"""题面两项硬性要求的专项测试：

1. 多行共用同一审核编号时仍逐行对应，并报告错误绑定的行；
2. 单条行证明不能被搬到另一列顺序（或版本/系数/常数/另一行）下通过。
"""

import os
import random
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)
for _p in (ROOT, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: E402
from audit_relation import (  # noqa: E402
    AUDIT_ID_MISMATCH,
    AUDIT_SEQUENCE_MISMATCH,
    CONTEXT_MISMATCH,
    DUPLICATE_ROW_BINDING,
    PROOF_INVALID,
    PublicTable,
    TableHeader,
    links_by_audit_sequence,
    proof_from_json,
    proof_to_json,
    resolve_link,
    verify_relation,
    verify_row,
)


class TestSharedAuditNumberRowCorrespondence(unittest.TestCase):
    def setUp(self):
        self.b = helpers.build_bundle()

    def test_occurrence_links_are_one_to_one(self):
        links = self.b.links
        a_rows = [l.a.row_index for l in links]
        b_rows = [l.b.row_index for l in links]
        self.assertEqual(len(set(a_rows)), len(a_rows))
        self.assertEqual(len(set(b_rows)), len(b_rows))
        dup = [l for l in links if l.a.audit_id == "AUD-001"]
        self.assertEqual([l.a.sequence for l in dup], [1, 2, 3])
        self.assertEqual([l.b.sequence for l in dup], [1, 2, 3])

    def test_swap_two_rows_under_same_audit_reports_both_rows(self):
        b = self.b
        # 故意把 AUD-001 的第 1、2 条在乙表侧互换绑定。
        wrong_links = (
            resolve_link(b.table_a, b.table_b, 0, 1),  # A 第1条 -> B 第2条
            resolve_link(b.table_a, b.table_b, 1, 0),  # A 第2条 -> B 第1条
            resolve_link(b.table_a, b.table_b, 2, 2),
            resolve_link(b.table_a, b.table_b, 3, 3),
            resolve_link(b.table_a, b.table_b, 4, 4),
        )
        report = verify_relation(
            b.group, b.rel, b.table_a, b.table_b, b.proof, links=wrong_links
        )
        self.assertFalse(report.ok)
        codes = report.codes()
        self.assertEqual(codes[0], AUDIT_SEQUENCE_MISMATCH)
        self.assertEqual(codes[1], AUDIT_SEQUENCE_MISMATCH)
        # 未被调换的行仍然通过（证明行按位置对齐）。
        self.assertEqual(codes[2:], ["OK", "OK", "OK"])

        failed = report.failed_rows
        self.assertEqual(len(failed), 2)
        # 位置 0：甲行 0 -> 乙行 1；位置 1：甲行 1 -> 乙行 0。
        expected_pairs = [(0, 1), (1, 0)]
        for result, (expected_a, expected_b) in zip(failed, expected_pairs):
            self.assertEqual((result.a_row, result.b_row),
                             (expected_a, expected_b))
            self.assertEqual(result.audit_a, "AUD-001")
            self.assertEqual(result.audit_b, "AUD-001")
            self.assertFalse(result.binding_ok)
            self.assertFalse(result.equation_ok)
            self.assertIn("AUD-001", result.detail)
            self.assertIn(f"甲表行下标 {expected_a}", result.detail)
            self.assertIn(f"乙表行下标 {expected_b}", result.detail)

    def test_cross_audit_id_pairing_reported(self):
        b2 = helpers.build_two_audit_bundle()
        swapped = (
            resolve_link(b2.table_a, b2.table_b, 0, 1),  # ALPHA -> BETA
            resolve_link(b2.table_a, b2.table_b, 1, 0),  # BETA  -> ALPHA
        )
        report = verify_relation(
            b2.group, b2.rel, b2.table_a, b2.table_b, b2.proof, links=swapped
        )
        self.assertFalse(report.ok)
        self.assertEqual(report.codes(), [AUDIT_ID_MISMATCH, AUDIT_ID_MISMATCH])
        for result in report.results:
            self.assertFalse(result.binding_ok)
            self.assertIn("审核编号不同", result.detail)

    def test_duplicate_binding_is_reported(self):
        b = self.b
        # 第 0 条链接被位置 0 和位置 1 重复引用。
        dup_links = (
            b.links[0], b.links[0], b.links[2], b.links[3], b.links[4]
        )
        report = verify_relation(
            b.group, b.rel, b.table_a, b.table_b, b.proof, links=dup_links
        )
        self.assertFalse(report.ok)
        self.assertIn(DUPLICATE_ROW_BINDING, report.codes())
        dup_positions = [r.position for r in report.results
                         if r.code == DUPLICATE_ROW_BINDING]
        self.assertEqual(set(dup_positions), {0, 1})

    def test_missing_occurrence_on_b_side_raises(self):
        # 甲表 AUD-DUP 两行，乙表只有一行同编号 -> 无法逐行对应。
        from audit_relation import make_secret_table

        ha = TableHeader("A", "v", ("x",))
        hb = TableHeader("B", "v", ("y",))
        sa = make_secret_table(ha, ["DUP", "DUP"], [[1], [2]],
                               group=helpers.GROUP, rng=random.Random(1))
        sb = make_secret_table(hb, ["DUP"], [[3]],
                               group=helpers.GROUP, rng=random.Random(2))
        with self.assertRaises(Exception):
            links_by_audit_sequence(sa, sb)

    def test_interleaved_audit_numbers_still_pair_row_by_row(self):
        # 两个审核编号的行在表中交错：A1, B1, A1, B1；
        # 配对必须按 (审核编号, 出现序号) 而不是按位置相邻。
        from audit_relation import Relation, Term, make_secret_table, prove_relation

        group = helpers.GROUP
        q = group.q
        ha = TableHeader("A", "A-interleave", ("debit", "tax"))
        hb = TableHeader("B", "B-interleave", ("total",))
        rel = Relation((Term(0, 1), Term(1, 2)), 0, 7)
        ids = ["A1", "B1", "A1", "B1"]
        values_a = [
            [100, 5],   # 110 -> B 103
            [50, 3],    # 56  -> B 49
            [0, 0],     # 0   -> B q-7
            [10, 0],    # 10  -> B 3
        ]
        values_b = [[103], [49], [q - 7], [3]]
        sa = make_secret_table(ha, ids, values_a, group=group,
                               rng=random.Random(21))
        sb = make_secret_table(hb, ids, values_b, group=group,
                               rng=random.Random(22))
        ta, tb = sa.public(group), sb.public(group)

        links = links_by_audit_sequence(sa, sb)
        # 按甲表行位置排序后的逐行坐标：同审核编号同序号配对。
        coordinates = [
            (l.a.audit_id, l.a.row_index, l.a.sequence,
             l.b.audit_id, l.b.row_index, l.b.sequence)
            for l in links
        ]
        self.assertEqual(
            coordinates,
            [
                ("A1", 0, 1, "A1", 0, 1),
                ("B1", 1, 1, "B1", 1, 1),
                ("A1", 2, 2, "A1", 2, 2),
                ("B1", 3, 2, "B1", 3, 2),
            ],
        )
        proof = prove_relation(group, rel, links, sa, sb,
                                rng=random.Random(23))
        report = verify_relation(group, rel, ta, tb, proof)
        self.assertTrue(report.ok, msg=report.summary())
        self.assertEqual(report.codes(), ["OK"] * 4)

        # 交错语境下把 A1 第 1 条错绑到 B 表 A1 第 2 条（行下标 2），
        # 绑定层必须报告序号不匹配，且对应证明行不通过。
        wrong = (
            resolve_link(ta, tb, 0, 2),
            links[1],
            resolve_link(ta, tb, 2, 0),
            links[3],
        )
        wrong_report = verify_relation(group, rel, ta, tb, proof, links=wrong)
        self.assertFalse(wrong_report.ok)
        self.assertEqual(wrong_report.codes()[0], AUDIT_SEQUENCE_MISMATCH)
        self.assertEqual(wrong_report.codes()[2], AUDIT_SEQUENCE_MISMATCH)
        self.assertEqual(wrong_report.codes()[1], "OK")
        self.assertEqual(wrong_report.codes()[3], "OK")


class TestSingleRowProofNotPortableAcrossOrdering(unittest.TestCase):
    def setUp(self):
        self.b = helpers.build_bundle()
        self.link0 = self.b.links[0]
        self.row0 = self.b.proof.rows[0]

    def test_control_original_context_passes(self):
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            self.b.table_a, self.b.table_b, self.row0,
        )
        self.assertTrue(result.ok, msg=result.detail)

    def test_reordered_field_order_with_permuted_commitments_rejected(self):
        # 列顺序 [debit, tax] -> [tax, debit]，承诺列同步置换。
        new_header = TableHeader(
            self.b.ha.table_id, self.b.ha.version, ("tax", "debit")
        )
        reordered_table = PublicTable(
            new_header,
            self.b.table_a.audit_ids,
            tuple(tuple(reversed(row)) for row in self.b.table_a.commitments),
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            reordered_table, self.b.table_b, self.row0,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, CONTEXT_MISMATCH)
        self.assertFalse(result.context_ok)
        # 关键：即便绕过摘要比较，重算的 Schnorr 方程也不成立。
        self.assertFalse(result.equation_ok)

    def test_field_order_relabel_without_moving_commitments_rejected(self):
        new_header = TableHeader(
            self.b.ha.table_id, self.b.ha.version, ("tax", "debit")
        )
        relabeled_table = PublicTable(
            new_header, self.b.table_a.audit_ids, self.b.table_a.commitments
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            relabeled_table, self.b.table_b, self.row0,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, CONTEXT_MISMATCH)
        self.assertFalse(result.equation_ok)

    def test_version_change_rejected(self):
        new_header = TableHeader(
            self.b.ha.table_id, "A-version-TAMPERED", self.b.ha.field_order
        )
        changed = PublicTable(
            new_header, self.b.table_a.audit_ids, self.b.table_a.commitments
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            changed, self.b.table_b, self.row0,
        )
        self.assertEqual(result.code, CONTEXT_MISMATCH)
        self.assertFalse(result.equation_ok)

    def test_b_table_field_order_change_rejected(self):
        new_hb = TableHeader(
            self.b.hb.table_id, self.b.hb.version, ("total-renamed",)
        )
        changed_b = PublicTable(
            new_hb, self.b.table_b.audit_ids, self.b.table_b.commitments
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            self.b.table_a, changed_b, self.row0,
        )
        self.assertEqual(result.code, CONTEXT_MISMATCH)

    def test_coefficient_change_rejected(self):
        from audit_relation import Relation, Term

        changed_rel = Relation((Term(0, 1), Term(1, 3)), 0, 7)
        result = verify_row(
            self.b.group, changed_rel, self.link0,
            self.b.table_a, self.b.table_b, self.row0,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, CONTEXT_MISMATCH)
        self.assertFalse(result.equation_ok)

    def test_constant_change_rejected(self):
        from audit_relation import Relation

        changed_rel = Relation(self.b.rel.a_terms, 0, 8)
        result = verify_row(
            self.b.group, changed_rel, self.link0,
            self.b.table_a, self.b.table_b, self.row0,
        )
        self.assertEqual(result.code, CONTEXT_MISMATCH)
        self.assertFalse(result.equation_ok)

    def test_proof_moved_to_another_row_commitments_rejected(self):
        # 上下文（表头/链接坐标）不变，但第 0 行承诺被换成第 3 行的承诺。
        rows = list(self.b.table_a.commitments)
        swapped_rows = list(rows)
        swapped_rows[0] = rows[3]
        other_row_table = PublicTable(
            self.b.ha, self.b.table_a.audit_ids, tuple(swapped_rows)
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            other_row_table, self.b.table_b, self.row0,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, PROOF_INVALID)
        self.assertTrue(result.context_ok)
        self.assertFalse(result.equation_ok)

    def test_proof_moved_to_another_link_rejected(self):
        other_link = self.b.links[1]
        result = verify_row(
            self.b.group, self.b.rel, other_link,
            self.b.table_a, self.b.table_b, self.row0,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, CONTEXT_MISMATCH)

    def test_transplant_after_json_roundtrip_still_rejected(self):
        restored = proof_from_json(proof_to_json(self.b.proof))
        new_header = TableHeader(
            self.b.ha.table_id, self.b.ha.version, ("tax", "debit")
        )
        reordered = PublicTable(
            new_header,
            self.b.table_a.audit_ids,
            tuple(tuple(reversed(row)) for row in self.b.table_a.commitments),
        )
        result = verify_row(
            self.b.group, self.b.rel, self.link0,
            reordered, self.b.table_b, restored.rows[0],
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.code, CONTEXT_MISMATCH)


if __name__ == "__main__":
    unittest.main(verbosity=2)
