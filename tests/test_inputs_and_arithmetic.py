"""输入形式、精确算术与报告结构测试。"""

import unittest
from fractions import Fraction

from discrete_acceptance import (
    DirectionAudit,
    MechanismAuditReport,
    MechanismSpecError,
    ReceiptMass,
    aggregate_receipts,
    audit_mechanism,
)


class TestRationalInputForms(unittest.TestCase):
    def test_int_fraction_string_and_tuple_forms_are_equivalent(self):
        rmap = {"a": "A", "b": "B"}
        # 同一组分布分别用 int、Fraction、有理数字符串、(分子, 分母) 表达。
        variants = [
            ({"a": 1, "b": 0}, {"a": 0, "b": 1}),
            (
                {"a": Fraction(1), "b": Fraction(0)},
                {"a": Fraction(0), "b": Fraction(1)},
            ),
            (
                {"a": "1", "b": "0/1"},
                {"a": "0", "b": "1/1"},
            ),
            (
                {"a": (1, 1), "b": (0, 1)},
                {"a": (0, 1), "b": (1, 1)},
            ),
        ]
        reports = [
            audit_mechanism(d0, d1, rmap, multiplier="1", allowed_delta=(1, 1))
            for d0, d1 in variants
        ]
        for report in reports:
            self.assertIsInstance(report, MechanismAuditReport)
            self.assertEqual(report.multiplier, Fraction(1))
            self.assertEqual(report.allowed_delta, Fraction(1))
            self.assertEqual(report.forward.max_excess, 1)
            self.assertTrue(report.accepted)  # delta=1 兜底
        # 四种输入形式产生完全一致的结果。
        self.assertEqual(
            reports[0].forward.attaining_receipts,
            reports[1].forward.attaining_receipts,
        )
        self.assertEqual(
            reports[0].forward.max_excess, reports[3].forward.max_excess
        )

    def test_fraction_multiplier_is_exact(self):
        # m = 2/3，验证放大按精确分数执行而非浮点近似。
        dist0 = {"a": Fraction(1, 3), "b": Fraction(2, 3)}
        dist1 = {"a": Fraction(1, 2), "b": Fraction(1, 2)}
        rmap = {"a": "A", "b": "B"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=Fraction(2, 3))
        forward = report.forward
        masses = {rm.receipt: rm for rm in forward.receipt_masses}
        # A: 1/3 - (2/3)(1/2) = 1/3 - 1/3 = 0
        self.assertEqual(masses["A"].per_receipt_excess, 0)
        # B: 2/3 - (2/3)(1/2) = 2/3 - 1/3 = 1/3
        self.assertEqual(masses["B"].per_receipt_excess, Fraction(1, 3))
        self.assertEqual(forward.max_excess, Fraction(1, 3))
        self.assertEqual(forward.attaining_receipts, frozenset({"B"}))

    def test_no_floating_point_drift_on_repeating_fractions(self):
        # 1/3 这类无限循环小数用 float 会产生比较误差，Fraction 必须精确。
        dist0 = {"a": Fraction(1, 3), "b": Fraction(2, 3)}
        dist1 = dict(dist0)
        rmap = {"a": "A", "b": "B"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=Fraction(1, 3))
        # 同分布、m=1/3：每项超额 = (1-m)*P，精确非零但可精确求和。
        expected_a = Fraction(1, 3) - Fraction(1, 3) * Fraction(1, 3)
        self.assertEqual(expected_a, Fraction(2, 9))
        masses = {rm.receipt: rm for rm in report.forward.receipt_masses}
        self.assertEqual(masses["A"].per_receipt_excess, Fraction(2, 9))
        self.assertEqual(masses["B"].per_receipt_excess, Fraction(4, 9))
        self.assertEqual(report.forward.max_excess, Fraction(2, 3))
        # 总和满足 (1-m) * 1 = 2/3 的质量守恒恒等式。
        self.assertEqual(
            sum(rm.per_receipt_excess for rm in report.forward.receipt_masses),
            Fraction(2, 3),
        )

    def test_float_inputs_are_rejected(self):
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": 1.0}, {"a": 1}, rmap, multiplier=1)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": 1}, {"a": 1}, rmap, multiplier=0.5)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                {"a": 1}, {"a": 1}, rmap, multiplier=1, allowed_delta=0.01
            )

    def test_composite_hashable_receipts(self):
        # 公开回执可以是元组等复合可哈希对象，模拟带重试/拒答字段的整组回执：
        # (status, retries, value) 三元组整体作为客户端可见单元比较。
        receipt_ok = ("ok", 0, "v1")
        receipt_retry = ("ok", 1, "v1")
        receipt_refused = ("refused", 2, None)
        dist0 = {
            "p1": Fraction(7, 10),
            "p2": Fraction(2, 10),
            "p3": Fraction(1, 10),
        }
        dist1 = {
            "p1": Fraction(8, 10),
            "p2": Fraction(1, 10),
            "p3": Fraction(1, 10),
        }
        rmap = {
            "p1": receipt_ok,
            "p2": receipt_retry,
            "p3": receipt_refused,
        }
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        self.assertEqual(
            report.forward.attaining_receipts, frozenset({receipt_retry})
        )
        self.assertEqual(report.forward.max_excess, Fraction(1, 10))
        # 反向：一次成功回执的概率高出 1/10。
        self.assertEqual(
            report.backward.attaining_receipts, frozenset({receipt_ok})
        )
        # 拒答回执两侧相同，属于零超额。
        self.assertEqual(
            report.forward.tied_zero_receipts, frozenset({receipt_refused})
        )

    def test_custom_dataset_names_appear_in_directions(self):
        dist0 = {"a": 1}
        dist1 = {"b": 1}
        rmap = {"a": "A", "b": "B"}
        report = audit_mechanism(
            dist0, dist1, rmap, multiplier=1, names=("alice", "bob")
        )
        self.assertEqual(report.forward.direction, ("alice", "bob"))
        self.assertEqual(report.backward.direction, ("bob", "alice"))
        self.assertIs(
            report.direction("alice", "bob"), report.forward
        )
        with self.assertRaises(KeyError):
            report.direction("0", "1")

    def test_report_dataclasses_are_frozen(self):
        dist0 = {"a": 1}
        report = audit_mechanism(dist0, dict(dist0), {"a": "A"}, multiplier=1)
        with self.assertRaises(Exception):
            report.forward.max_excess = 5  # type: ignore[misc]
        self.assertIsInstance(report.forward, DirectionAudit)
        self.assertIsInstance(report.forward.receipt_masses[0], ReceiptMass)

    def test_aggregate_helper_rejects_bad_inputs_directly(self):
        with self.assertRaises(MechanismSpecError):
            aggregate_receipts({"a": Fraction(1, 2)}, {"a": "A"})
        with self.assertRaises(MechanismSpecError):
            aggregate_receipts({"a": "1/2", "b": "1/3"}, {"a": "A", "b": "B"})


if __name__ == "__main__":
    unittest.main()
