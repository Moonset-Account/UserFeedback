"""输入规格校验与端到端验收场景测试。"""

import unittest
from fractions import Fraction

from discrete_acceptance import (
    MechanismSpecError,
    audit_mechanism,
)


class TestValidation(unittest.TestCase):
    def test_distribution_must_sum_to_one(self):
        rmap = {"a": "A", "b": "B"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                {"a": Fraction(1, 2), "b": Fraction(1, 3)},
                {"a": Fraction(1, 2), "b": Fraction(1, 2)},
                rmap,
                multiplier=1,
            )
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                {"a": 1, "b": 1},
                {"a": 1},
                rmap,
                multiplier=1,
            )

    def test_negative_probability_rejected(self):
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                {"a": Fraction(-1, 2), "b": Fraction(3, 2)},
                {"a": 1},
                {"a": "A", "b": "B"},
                multiplier=1,
            )

    def test_missing_receipt_mapping_rejected(self):
        dist0 = {"a": Fraction(1, 2), "b": Fraction(1, 2)}
        dist1 = {"a": 1}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist0, dist1, {"a": "A"}, multiplier=1)

    def test_extra_unknown_path_in_mapping_rejected(self):
        dist0 = {"a": 1}
        dist1 = {"a": 1}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                dist0, dist1, {"a": "A", "ghost": "X"}, multiplier=1
            )

    def test_multiplier_must_be_positive(self):
        dist = {"a": 1}
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist, dict(dist), rmap, multiplier=0)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist, dict(dist), rmap, multiplier=-1)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist, dict(dist), rmap, multiplier=(1, 0))

    def test_delta_must_be_non_negative(self):
        dist = {"a": 1}
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(
                dist, dict(dist), rmap, multiplier=1, allowed_delta=-Fraction(1, 10)
            )

    def test_invalid_rational_strings_rejected(self):
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": "not-a-number"}, {"a": 1}, rmap, multiplier=1)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": ""}, {"a": 1}, rmap, multiplier=1)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": (1, 2)}, {"a": 1}, rmap, multiplier="oops")

    def test_boolean_probability_rejected(self):
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": True}, {"a": 1}, rmap, multiplier=1)

    def test_unhashable_receipt_rejected(self):
        dist0 = {"a": Fraction(1, 2), "b": Fraction(1, 2)}
        dist1 = {"a": 1, "b": 0}
        rmap = {"a": ["nested"], "b": "B"}  # list 不可哈希
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist0, dist1, rmap, multiplier=1)

    def test_invalid_names_rejected(self):
        dist = {"a": 1}
        rmap = {"a": "A"}
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist, dict(dist), rmap, 1, names=("same", "same"))
        with self.assertRaises(MechanismSpecError):
            audit_mechanism(dist, dict(dist), rmap, 1, names=("only",))

    def test_non_mapping_inputs_rejected(self):
        with self.assertRaises(MechanismSpecError):
            audit_mechanism([("a", 1)], {"a": 1}, {"a": "A"}, multiplier=1)
        with self.assertRaises(MechanismSpecError):
            audit_mechanism({"a": 1}, {"a": 1}, [("a", "A")], multiplier=1)


class TestEndToEndAcceptanceScenario(unittest.TestCase):
    def test_full_workflow_with_retries_and_refusals(self):
        # 合成场景：机制的内部输出区分「首次成功 / 重试后成功 / 拒答」，
        # 但客户端只看到 (result, retries) 整组回执；两个相邻数据集 d、d'
        # 的路径概率不同，验收需对整组回执判定。
        paths = ["fresh", "retry", "refuse"]
        rmap = {
            "fresh": ("return", 0),
            "retry": ("return", 1),
            "refuse": ("refused", 2),
        }
        # d:   60% 首次成功, 30% 重试, 10% 拒答
        dist_d = {
            "fresh": Fraction(6, 10),
            "retry": Fraction(3, 10),
            "refuse": Fraction(1, 10),
        }
        # d':  62% 首次成功, 28% 重试, 10% 拒答
        dist_dp = {
            "fresh": Fraction(62, 100),
            "retry": Fraction(28, 100),
            "refuse": Fraction(10, 100),
        }
        report = audit_mechanism(
            dist_d,
            dist_dp,
            rmap,
            multiplier=Fraction(1, 1),
            allowed_delta=Fraction(2, 100),
            names=("d", "d'"),
        )

        # d -> d'：重试回执超额 30/100 - 28/100 = 2/100，恰在 delta 边界。
        fwd = report.forward
        self.assertEqual(fwd.direction, ("d", "d'"))
        self.assertEqual(fwd.attaining_receipts, frozenset({("return", 1)}))
        self.assertEqual(fwd.max_excess, Fraction(2, 100))
        self.assertTrue(fwd.accepted)

        # d' -> d：首次成功回执超额 62/100 - 60/100 = 2/100。
        bwd = report.backward
        self.assertEqual(bwd.attaining_receipts, frozenset({("return", 0)}))
        self.assertEqual(bwd.max_excess, Fraction(2, 100))
        self.assertTrue(bwd.accepted)

        # 拒答两侧相同 -> 零超额；整体两个方向都在边界内，验收通过。
        self.assertIn(("refused", 2), fwd.tied_zero_receipts)
        self.assertTrue(report.accepted)

        # 收紧 delta 一个极小的精确步长即失败，证明判定确实基于精确比较。
        strict = audit_mechanism(
            dist_d,
            dist_dp,
            rmap,
            multiplier=1,
            allowed_delta=Fraction(2, 100) - Fraction(1, 10**6),
            names=("d", "d'"),
        )
        self.assertFalse(strict.accepted)

        # 客户端视角：任意事件都可手工核算，例如只看「所有带返回值的回执」。
        returned = {("return", 0), ("return", 1)}
        # d 侧返回概率 90/100，d' 侧 90/100，合事件超额为 0。
        self.assertEqual(fwd.event_excess(returned), 0)


if __name__ == "__main__":
    unittest.main()
