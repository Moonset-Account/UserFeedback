"""合组语义与边界交错测试。

重点覆盖题面强调的两点：
1. 两条内部路径显示成同一回执时，概率必须先合并再比较；
2. 每项单独看都合格，合在一起仍可能超过许可——最大超额事件是所有正单项
   超额回执的并集，而非逐个回执判定。
"""

import unittest
from fractions import Fraction
from itertools import combinations

from discrete_acceptance import audit_mechanism


class TestMergingAndSubsetComposition(unittest.TestCase):
    def test_two_internal_paths_render_same_receipt(self):
        # data0 下两条内部路径 a、b 对外都是回执 R1，必须合并成 1/2+1/6=2/3。
        dist0 = {
            "a": Fraction(1, 2),
            "b": Fraction(1, 6),
            "c": Fraction(1, 3),
        }
        dist1 = {
            "a": Fraction(1, 3),
            "b": Fraction(1, 3),
            "c": Fraction(1, 3),
        }
        rmap = {"a": "R1", "b": "R1", "c": "R2"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        forward = report.forward
        masses = {rm.receipt: rm for rm in forward.receipt_masses}
        self.assertEqual(masses["R1"].mass_from, Fraction(2, 3))
        self.assertEqual(masses["R1"].mass_to, Fraction(2, 3))
        self.assertEqual(masses["R1"].per_receipt_excess, 0)
        self.assertEqual(masses["R2"].per_receipt_excess, 0)
        self.assertEqual(forward.max_excess, 0)
        self.assertTrue(report.accepted)

    def test_each_receipt_alone_passes_but_union_exceeds_delta(self):
        # 构造三个回执，各自的正向超额都是 1/100：
        # 单独任一回执都满足 delta=1/50，但三者合并为 3/100 > 1/50。
        # data0：三个目标回执各占 2/100，其余 94/100 落在中性回执 N。
        dist0 = {
            "p0": Fraction(2, 100),
            "p1": Fraction(2, 100),
            "p2": Fraction(2, 100),
            "pn": Fraction(94, 100),
        }
        # data1：三个目标回执各占 1/100，中性回执吸收剩余 97/100。
        dist1 = {
            "p0": Fraction(1, 100),
            "p1": Fraction(1, 100),
            "p2": Fraction(1, 100),
            "pn": Fraction(97, 100),
        }
        rmap = {
            "p0": "R0",
            "p1": "R1",
            "p2": "R2",
            "pn": "N",
        }
        report = audit_mechanism(
            dist0, dist1, rmap, multiplier=1, allowed_delta=Fraction(1, 50)
        )
        forward = report.forward

        # 每个正单项超额恰为 1/100，单项都 <= delta。
        for rm in forward.receipt_masses:
            if rm.receipt in {"R0", "R1", "R2"}:
                self.assertEqual(rm.per_receipt_excess, Fraction(1, 100))
                self.assertLessEqual(rm.per_receipt_excess, forward.allowed_delta)

        # 但最大超额事件是三者并集，3/100 > 1/50(=2/100)，验收失败。
        self.assertEqual(
            forward.attaining_receipts, frozenset({"R0", "R1", "R2"})
        )
        self.assertEqual(forward.max_excess, Fraction(3, 100))
        self.assertFalse(forward.accepted)
        self.assertFalse(report.accepted)

    def test_attaining_set_matches_exhaustive_enumeration_of_all_events(self):
        # 小规模回执空间下暴力枚举所有公开事件（含空集），验证：
        # 1) attaining_receipts 的超额等于全局最大值；
        # 2) 不存在任何事件超过它；
        # 3) 其他事件达到同样最大值，当且仅当它 = 达标集 ∪ 任意零超额回执。
        dist0 = {"a": Fraction(1, 2), "b": Fraction(1, 3), "c": Fraction(1, 6)}
        dist1 = {"a": Fraction(1, 4), "b": Fraction(1, 3), "c": Fraction(5, 12)}
        rmap = {"a": "A", "b": "B", "c": "C"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        forward = report.forward
        receipts = ["A", "B", "C"]

        all_events = []
        for size in range(len(receipts) + 1):
            all_events.extend(
                frozenset(combo) for combo in combinations(receipts, size)
            )
        scored = {ev: forward.event_excess(ev) for ev in all_events}
        brute_max = max(scored.values())

        self.assertEqual(forward.max_excess, brute_max)
        self.assertEqual(
            scored[frozenset(forward.attaining_receipts)], brute_max
        )
        # 空事件恒为 0，最大值因此恒非负。
        self.assertEqual(scored[frozenset()], 0)
        self.assertGreaterEqual(brute_max, 0)

        zero_set = forward.tied_zero_receipts
        for event, value in scored.items():
            if value == brute_max:
                # 达标事件 = 正超额回执全体 + 零超额回执的任意子集。
                self.assertTrue(forward.attaining_receipts.issubset(event))
                self.assertTrue(event.issubset(
                    forward.attaining_receipts | zero_set
                ))
            else:
                self.assertLess(value, brute_max)

    def test_zero_excess_receipts_listed_separately_and_optional_in_event(self):
        # B 的两侧概率恰好相等（单项超额 0），只能进 tied_zero，不进达标集。
        dist0 = {"a": Fraction(3, 4), "b": Fraction(1, 4)}
        dist1 = {"a": Fraction(1, 4), "b": Fraction(1, 4),
                 "c": Fraction(1, 2)}
        rmap = {"a": "A", "b": "B", "c": "C"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        forward = report.forward
        self.assertEqual(forward.attaining_receipts, frozenset({"A"}))
        self.assertEqual(forward.tied_zero_receipts, frozenset({"B"}))
        # 把零超额回执加入事件不改变超额值。
        self.assertEqual(
            forward.event_excess({"A"}),
            forward.event_excess({"A", "B"}),
        )
        self.assertEqual(forward.max_excess, Fraction(1, 2))

    def test_delta_boundary_equality_is_accepted(self):
        # max_excess 恰好等于 delta：<= 判定，边界上验收通过。
        dist0 = {"a": Fraction(2, 3), "b": Fraction(1, 3)}
        dist1 = {"a": Fraction(1, 3), "b": Fraction(2, 3)}
        rmap = {"a": "A", "b": "B"}
        ok = audit_mechanism(
            dist0, dist1, rmap, multiplier=1, allowed_delta=Fraction(1, 3)
        )
        self.assertEqual(ok.forward.max_excess, Fraction(1, 3))
        self.assertTrue(ok.forward.accepted)
        self.assertTrue(ok.accepted)

        tighter = audit_mechanism(
            dist0, dist1, rmap, multiplier=1,
            allowed_delta=Fraction(1, 3) - Fraction(1, 10**9),
        )
        self.assertFalse(tighter.accepted)

    def test_backward_direction_is_independent(self):
        # 正向有正超额、反向没有，两个方向必须独立计算独立给结论。
        dist0 = {"x": Fraction(3, 4), "y": Fraction(1, 4)}
        dist1 = {"x": Fraction(1, 2), "y": Fraction(1, 2)}
        rmap = {"x": "X", "y": "Y"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        # 正向：X 超额 1/4，Y 为 -1/4。
        self.assertEqual(report.forward.max_excess, Fraction(1, 4))
        self.assertEqual(report.forward.attaining_receipts, frozenset({"X"}))
        # 反向：Y 超额 1/4，X 为 -1/4。
        self.assertEqual(report.backward.max_excess, Fraction(1, 4))
        self.assertEqual(report.backward.attaining_receipts, frozenset({"Y"}))
        self.assertEqual(report.direction("0", "1"), report.forward)
        self.assertEqual(report.direction("1", "0"), report.backward)

    def test_zero_probability_paths_are_allowed(self):
        # 显式零概率路径合法，不贡献质量；其回执若无正概率支撑则不出现。
        dist0 = {"a": Fraction(1, 1), "b": 0}
        dist1 = {"a": Fraction(1, 1), "b": 0}
        rmap = {"a": "A", "b": "B"}
        report = audit_mechanism(dist0, dist1, rmap, multiplier=1)
        receipts = {rm.receipt for rm in report.forward.receipt_masses}
        self.assertEqual(receipts, {"A"})
        self.assertTrue(report.accepted)


if __name__ == "__main__":
    unittest.main()
