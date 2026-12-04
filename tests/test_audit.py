"""audit 编排与内置合成场景的端到端断言。"""

import json
import os
import sys
import unittest
from itertools import combinations

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from custody_acceptance.audit import APPROVED_ONLY, SCHEME_ONLY, audit, verify_acceptance
from custody_acceptance.condition import parse_condition
from custody_acceptance.field import modinv
from custody_acceptance.scheme import LinearSharingScheme
from custody_acceptance.synthetic import (
    P,
    all_scenarios,
    approval_any_too_wide_scenario,
    exact_nested_pair_scenario,
    multirow_alice_scenario,
    nested_interleaved_witness_scenario,
    twelve_party_exact_scenario,
    twelve_party_threshold_gap_scenario,
)


class TestBuiltinScenarios(unittest.TestCase):
    def test_all_scenarios_self_consistent_and_expected(self):
        for sc in all_scenarios():
            with self.subTest(scenario=sc.name):
                report = sc.run()
                self.assertEqual(report.total_subsets, 1 << len(report.parties))
                # JSON 必须可序列化（包含全部系数/见证）
                payload = report.to_dict()
                text = json.dumps(payload, ensure_ascii=False)
                self.assertIn(sc.name, text)
                if sc.expected_match is not None:
                    self.assertEqual(report.matches, sc.expected_match)
                if sc.expected_min_size is not None:
                    self.assertEqual(
                        report.minimum_discrepancy_size, sc.expected_min_size
                    )
                # 每个差异都必须携带验收材料
                for v in report.discrepancies:
                    if v.reconstructable:
                        self.assertIsNotNone(v.coefficients)
                        self.assertIsNone(v.witness)
                    else:
                        self.assertIsNone(v.coefficients)
                        self.assertIsNotNone(v.witness)
                        self.assertTrue(v.witness.seen_equal)

    def test_s1_exact_nested_match(self):
        sc = exact_nested_pair_scenario()
        report = sc.run()
        self.assertTrue(report.matches)
        self.assertIsNone(report.minimum_discrepancy_size)
        self.assertEqual(report.counts["reconstructable"], 4)
        self.assertEqual(report.counts["approved"], 4)
        self.assertEqual(report.counts["matching"], 8)
        self.assertIn("恰好相等", report.render_text())

    def test_s2_approval_too_wide_minimum_witnesses(self):
        sc = approval_any_too_wide_scenario()
        report = sc.run()
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 1)
        min_subsets = tuple(v.subset for v in report.minimum_discrepancies)
        self.assertEqual(
            min_subsets, (("甲",), ("乙",), ("丙",))
        )
        for v in report.minimum_discrepancies:
            self.assertEqual(v.discrepancy_kind, APPROVED_ONLY)
            self.assertFalse(v.reconstructable)
            w = v.witness
            # 单人单行 [1,x]：归一化核向量 z=(1, -x^{-1} mod p)，满足 1+x·z1=0
            row = v.row_indices[0]
            x = sc.matrix[row][1]
            self.assertEqual(w.relation, (1, (-modinv(x, P)) % P))
            self.assertEqual(w.seen_shares_a, w.seen_shares_b)
        # 规模 >=2 的集合两边都为真，不再有差异
        self.assertEqual(report.counts[APPROVED_ONLY], 3)
        self.assertEqual(report.counts[SCHEME_ONLY], 0)

    def test_s3_multirow_alice_minimum_coefficients(self):
        sc = multirow_alice_scenario()
        report = sc.run()
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 1)
        self.assertEqual(
            tuple(v.subset for v in report.minimum_discrepancies), (("甲",),)
        )
        v = report.minimum_discrepancies[0]
        self.assertEqual(v.discrepancy_kind, SCHEME_ONLY)
        self.assertTrue(v.reconstructable)
        self.assertEqual(v.coefficients.coefficients, (52, 50))
        self.assertEqual(v.coefficients.row_indices, (0, 2))
        # 端到端：用报告系数组合真实份额
        scheme = sc.build_scheme()
        shares = scheme.share(7, [11])
        self.assertEqual(v.coefficients.combine(
            [shares[i] for i in v.coefficients.row_indices]), 7)
        # 文本报告包含系数与手算公式
        text = report.render_text()
        self.assertIn("c = 52", text)
        self.assertIn("c = 50", text)

    def test_s4_twelve_party_gap_counts_and_min_group(self):
        sc = twelve_party_threshold_gap_scenario()
        report = sc.run()
        self.assertEqual(len(report.parties), 12)
        self.assertEqual(report.total_subsets, 4096)
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 2)
        self.assertEqual(len(report.minimum_discrepancies), 66)  # C(12,2)
        self.assertTrue(
            all(v.discrepancy_kind == SCHEME_ONLY
                for v in report.minimum_discrepancies)
        )
        self.assertEqual(report.counts["reconstructable"], 4083)
        self.assertEqual(report.counts["approved"], 2510)
        self.assertEqual(report.counts[SCHEME_ONLY], 1573)
        self.assertEqual(report.counts[APPROVED_ONLY], 0)
        # 最小差异集合恰好是全部二人组合
        expected_pairs = set(combinations(sc.parties, 2))
        actual_pairs = {v.subset for v in report.minimum_discrepancies}
        self.assertEqual(actual_pairs, expected_pairs)

    def test_s5_twelve_party_exact_match(self):
        sc = twelve_party_exact_scenario()
        report = sc.run()
        self.assertTrue(report.matches)
        self.assertEqual(report.total_subsets, 4096)
        self.assertEqual(report.counts["matching"], 4096)
        self.assertEqual(report.counts["discrepancies"], 0)

    def test_s6_nested_interleaved_hand_checked_family(self):
        sc = nested_interleaved_witness_scenario()
        report = sc.run()
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 1)
        self.assertEqual(
            tuple(v.subset for v in report.minimum_discrepancies), (("吴",),)
        )
        v = report.minimum_discrepancies[0]
        self.assertEqual(v.discrepancy_kind, APPROVED_ONLY)
        # 吴的行是 x=7 的 [1,7,49]；见证 z=(1,72,0)，因 1+7*72=505≡0
        self.assertEqual(v.witness.relation, (1, 72, 0))
        self.assertEqual(report.counts[APPROVED_ONLY], 7)
        self.assertEqual(report.counts[SCHEME_ONLY], 6)
        self.assertEqual(report.counts["reconstructable"], 51)
        self.assertEqual(report.counts["approved"], 52)


class TestAuditApiAndBoundaries(unittest.TestCase):
    def test_verify_acceptance_one_stop_api(self):
        report = verify_acceptance(
            prime=101,
            matrix=[[1, 1], [1, 2], [1, 3]],
            holders=["a", "b", "c"],
            condition={"op": "threshold", "k": 2, "children": ["a", "b", "c"]},
            name="API 冒烟",
        )
        self.assertTrue(report.matches)
        self.assertEqual(report.name, "API 冒烟")

    def test_k0_threshold_allows_empty_and_min_size_zero(self):
        scheme = LinearSharingScheme(
            101, [[1, 1], [1, 2], [1, 3]], ["a", "b", "c"]
        )
        report = audit(scheme, {"op": "threshold", "k": 0,
                               "children": ["a", "b", "c"]})
        self.assertFalse(report.matches)
        self.assertEqual(report.minimum_discrepancy_size, 0)
        self.assertEqual(len(report.minimum_discrepancies), 1)
        empty_v = report.minimum_discrepancies[0]
        self.assertEqual(empty_v.subset, ())
        self.assertEqual(empty_v.discrepancy_kind, APPROVED_ONLY)
        self.assertTrue(empty_v.witness.seen_equal)

    def test_threshold_k_greater_than_children_never_approves(self):
        scheme = LinearSharingScheme(
            101, [[1, 1], [1, 2], [1, 3]], ["a", "b", "c"]
        )
        report = audit(scheme, {"op": "threshold", "k": 5,
                                "children": ["a", "b", "c"]})
        self.assertEqual(report.counts["approved"], 0)
        # 所有可还原集合（规模>=2）都是 scheme-only；最小规模 2
        self.assertEqual(report.minimum_discrepancy_size, 2)
        self.assertEqual(len(report.minimum_discrepancies), 3)
        self.assertTrue(all(v.discrepancy_kind == SCHEME_ONLY
                             for v in report.minimum_discrepancies))

    def test_condition_referencing_extra_party_adds_roster(self):
        # 条件引用了没有行的参与方 d：名单自动扩展为 4 方，d 不贡献行
        scheme = LinearSharingScheme(
            101, [[1, 1], [1, 2]], ["a", "b"]
        )
        report = audit(scheme, {"op": "any", "children": ["a", "b", "d"]})
        self.assertEqual(report.parties, ("a", "b", "d"))
        self.assertEqual(report.total_subsets, 8)
        # {d} 与 {a? no} ... {d} 被批准但无行不可还原 -> 最小差异规模 1
        self.assertEqual(report.minimum_discrepancy_size, 1)
        min_subsets = {v.subset for v in report.minimum_discrepancies}
        self.assertIn(("d",), min_subsets)

    def test_explicit_parties_must_cover_holders(self):
        scheme = LinearSharingScheme(
            101, [[1, 1], [1, 2]], ["a", "b"]
        )
        with self.assertRaises(ValueError):
            audit(scheme, parse_condition("a"), parties=["a"])

    def test_report_dict_is_plain_json_data(self):
        sc = multirow_alice_scenario()
        report = sc.run()
        data = report.to_dict()
        encoded = json.dumps(data, ensure_ascii=False, sort_keys=True)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["minimum_discrepancy_size"], 1)
        # 差异里的系数/见证结构完整
        first = decoded["minimum_discrepancies"][0]
        self.assertEqual(first["coefficients"]["coefficients"], [52, 50])
        # S2 风格见证结构（用 S2 报告验证）
        s2 = approval_any_too_wide_scenario().run()
        w = s2.to_dict()["minimum_discrepancies"][0]["witness"]
        self.assertTrue(w["seen_equal"])
        self.assertNotEqual(w["input_a"]["secret"], w["input_b"]["secret"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
