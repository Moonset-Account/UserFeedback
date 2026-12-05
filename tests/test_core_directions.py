"""核心方向语义测试：同分布、紧乘法界、单边回执、确定性机制。

全部使用本地合成的有理数分布，不接触任何真实账户、设备或外部系统。
"""

import unittest
from fractions import Fraction

from discrete_acceptance import (
    MechanismAuditReport,
    aggregate_receipts,
    audit_mechanism,
)


class TestCoreDirections(unittest.TestCase):
    def test_identical_distributions_pass_for_m_equal_one(self):
        # 两个相邻数据集上机制完全同分布：任意 m<=1 都应零超额通过。
        dist = {"a": Fraction(1, 3), "b": Fraction(2, 3)}
        rmap = {"a": "R1", "b": "R2"}
        report = audit_mechanism(dist, dict(dist), rmap, multiplier=1)
        self.assertIsInstance(report, MechanismAuditReport)
        self.assertTrue(report.accepted)
        self.assertEqual(report.forward.max_excess, 0)
        self.assertEqual(report.backward.max_excess, 0)
        self.assertEqual(report.forward.attaining_receipts, frozenset())
        self.assertEqual(report.backward.attaining_receipts, frozenset())

    def test_tight_multiplicative_bound_randomized_response_style(self):
        # 合成的二元随机响应：data0 偏向 R0，data1 偏向 R1。
        # P0(R0)=3/4, P1(R0)=1/4；m=3 时 3*P1(R0)=3/4 恰好打平。
        dist0 = {"p0": Fraction(3, 4), "p1": Fraction(1, 4)}
        dist1 = {"p0": Fraction(1, 4), "p1": Fraction(3, 4)}
        rmap = {"p0": "R0", "p1": "R1"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=3)

        # 正向：R0 打平（3/4 - 3*1/4 = 0），R1 为负；最大超额 0。
        self.assertEqual(report.forward.max_excess, 0)
        self.assertEqual(report.forward.attaining_receipts, frozenset())
        self.assertEqual(report.backward.attaining_receipts, frozenset())
        self.assertTrue(report.accepted)

        # 把 m 调小到 2：正向 R0 超额 = 3/4 - 2*1/4 = 1/4，恰好是达标集合。
        report2 = audit_mechanism(dist0, dist1, rmap, multiplier=2)
        self.assertEqual(report2.forward.max_excess, Fraction(1, 4))
        self.assertEqual(report2.forward.attaining_receipts, frozenset({"R0"}))
        self.assertEqual(report2.backward.attaining_receipts, frozenset({"R1"}))
        self.assertFalse(report2.accepted)  # delta 默认 0，1/4 > 0

    def test_one_sided_receipt_only_visible_on_one_side(self):
        # 回执 R2 只在 data0 一侧出现：客户端在 data1 下永远看不到它。
        dist0 = {"a": Fraction(1, 2), "b": Fraction(1, 2)}
        dist1 = {"a": Fraction(1, 1)}
        rmap = {"a": "R1", "b": "R2"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        forward = report.forward
        # R2: 1/2 - 1*0 = 1/2；R1: 1/2 - 1 = -1/2。
        self.assertEqual(forward.max_excess, Fraction(1, 2))
        self.assertEqual(forward.attaining_receipts, frozenset({"R2"}))
        # 反向（data1 -> data0）：R1 从 1 降到 1/2，from 侧超额 1 - 1/2 = 1/2；
        # R2 在 from 侧（data1）质量为 0，单项超额为负，不进达标集。
        self.assertEqual(report.backward.max_excess, Fraction(1, 2))
        self.assertEqual(report.backward.attaining_receipts, frozenset({"R1"}))
        # 逐回执质量可核查。
        masses = {rm.receipt: rm for rm in forward.receipt_masses}
        self.assertEqual(masses["R2"].mass_from, Fraction(1, 2))
        self.assertEqual(masses["R2"].mass_to, 0)

    def test_deterministic_mechanism_same_receipt(self):
        # 两侧都是确定性机制且对外回执相同：客户端什么都区分不出来。
        dist0 = {"only": 1}
        dist1 = {"only": 1}
        report = audit_mechanism(dist0, dist1, {"only": "OK"}, multiplier=1)
        self.assertTrue(report.accepted)
        self.assertEqual(report.forward.max_excess, 0)

    def test_deterministic_mechanism_different_receipt_fails(self):
        # 两侧确定性地给出不同回执：事件 {YES} 的概率差为 1，必然失败。
        dist0 = {"path_yes": 1}
        dist1 = {"path_no": 1}
        rmap = {"path_yes": "YES", "path_no": "NO"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1, allowed_delta=1)
        self.assertEqual(report.forward.max_excess, 1)
        self.assertEqual(report.forward.attaining_receipts, frozenset({"YES"}))
        self.assertTrue(report.accepted)  # delta=1 边界恰好放行
        strict = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        self.assertFalse(strict.accepted)

    def test_aggregate_helper_sums_paths_sharing_receipt(self):
        dist = {
            "x": Fraction(1, 6),
            "y": Fraction(2, 6),
            "z": Fraction(3, 6),
        }
        rmap = {"x": "A", "y": "A", "z": "B"}
        masses = aggregate_receipts(dist, rmap)
        self.assertEqual(masses, {"A": Fraction(1, 2), "B": Fraction(1, 2)})


if __name__ == "__main__":
    unittest.main()
