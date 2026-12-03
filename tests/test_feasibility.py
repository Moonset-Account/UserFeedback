"""第一步：最低保证可行性检查、超额端口明细与输入校验测试。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wmmf import (  # noqa: E402
    AllocationEngine,
    Flow,
    Link,
    MinimumGuaranteeError,
    check_minimum_guarantees,
    compute_allocation,
    allocate,
    to_fraction,
)


def L(link_id, capacity):
    return Link(link_id, capacity)


def F(flow_id, path, weight=1, min_rate=0, max_rate=None):
    return Flow(flow_id, path, weight=weight, min_rate=min_rate, max_rate=max_rate)


class TestMinimumGuaranteeFeasibility(unittest.TestCase):
    def test_all_minimums_within_capacity(self):
        links = [L("L1", 10), L("L2", 7)]
        flows = [
            F("f1", ["L1"], min_rate=3),
            F("f2", ["L1", "L2"], min_rate=4),
            F("f3", ["L2"], min_rate=2),
        ]
        report = check_minimum_guarantees(links, flows)
        self.assertTrue(report.feasible)
        self.assertEqual(report.violations, ())
        # L1: f1 3 + f2 4 = 7；L2: f2 4 + f3 2 = 6
        self.assertEqual(report.min_loads["L1"], Fraction(7))
        self.assertEqual(report.min_loads["L2"], Fraction(6))

    def test_equality_boundary_is_feasible(self):
        # 最低保证之和恰好等于容量：边界情形必须判定为可行。
        report = check_minimum_guarantees(
            [L("L", 6)],
            [F("a", ["L"], min_rate=6), F("b", ["L"], min_rate=0)],
        )
        self.assertTrue(report.feasible)
        self.assertEqual(report.overloaded_links, ())

    def test_single_overloaded_link_details_exact(self):
        report = check_minimum_guarantees(
            [L("P1", 5)],
            [
                F("x1", ["P1"], min_rate=3),
                F("x2", ["P1"], min_rate=3),
            ],
        )
        self.assertFalse(report.feasible)
        self.assertEqual(len(report.violations), 1)
        v = report.violations[0]
        self.assertEqual(v.link_id, "P1")
        self.assertEqual(v.capacity, Fraction(5))
        self.assertEqual(v.required_minimum, Fraction(6))
        self.assertEqual(v.excess, Fraction(1))
        self.assertEqual(
            [(c.flow_id, c.min_rate) for c in v.contributions],
            [("x1", Fraction(3)), ("x2", Fraction(3))],
        )
        self.assertEqual(report.overloaded_links, ("P1",))

    def test_multiple_overloaded_links_all_listed(self):
        links = [L("P1", 4), L("P2", 5), L("OK", 100)]
        flows = [
            F("a", ["P1"], min_rate=3),
            F("b", ["P1"], min_rate=3),          # P1 需求 6，超额 2
            F("c", ["P2"], min_rate=8),          # P2 需求 8，超额 3
            F("d", ["OK"], min_rate=10),          # OK 恰好不超额
        ]
        report = check_minimum_guarantees(links, flows)
        self.assertFalse(report.feasible)
        self.assertEqual(report.overloaded_links, ("P1", "P2"))
        by_id = {v.link_id: v for v in report.violations}
        self.assertEqual(by_id["P1"].excess, Fraction(2))
        self.assertEqual(by_id["P1"].required_minimum, Fraction(6))
        self.assertEqual(by_id["P2"].excess, Fraction(3))
        self.assertEqual(by_id["P2"].required_minimum, Fraction(8))
        # 每个超额端口的贡献流都被具体列出
        self.assertEqual(
            {c.flow_id for c in by_id["P1"].contributions}, {"a", "b"}
        )
        self.assertEqual(
            {c.flow_id for c in by_id["P2"].contributions}, {"c"}
        )

    def test_fractional_overload_exact(self):
        report = check_minimum_guarantees(
            [L("P", "1/2")],
            [F("a", ["P"], min_rate="1/3"), F("b", ["P"], min_rate="1/3")],
        )
        self.assertFalse(report.feasible)
        v = report.violations[0]
        self.assertEqual(v.required_minimum, Fraction(2, 3))
        self.assertEqual(v.capacity, Fraction(1, 2))
        self.assertEqual(v.excess, Fraction(2, 3) - Fraction(1, 2))
        self.assertEqual(v.excess, Fraction(1, 6))

    def test_solve_returns_infeasible_result_without_raising(self):
        engine = AllocationEngine(
            [L("P", 2)], [F("a", ["P"], min_rate=3, max_rate=10)]
        )
        result = engine.solve()
        self.assertFalse(result.feasible)
        self.assertEqual(result.allocations, {})
        self.assertEqual(result.overloaded_links, ("P",))
        self.assertEqual(result.violations[0].excess, Fraction(1))
        # 不可行时 link_loads 保留最低保证需求，残量为负
        self.assertEqual(result.link_loads["P"], Fraction(3))
        self.assertEqual(result.residual_capacity["P"], Fraction(-1))
        self.assertIs(engine.last_result, result)

    def test_strict_allocate_raises_carrying_report(self):
        with self.assertRaises(MinimumGuaranteeError) as ctx:
            allocate([L("P", 1)], [F("a", ["P"], min_rate=2)])
        err = ctx.exception
        self.assertFalse(err.report.feasible)
        self.assertEqual(err.report.overloaded_links, ("P",))
        self.assertIn("P", str(err))
        self.assertIn("超额", str(err))

    def test_report_assert_feasible(self):
        report = check_minimum_guarantees(
            [L("P", 1)], [F("a", ["P"], min_rate=2)]
        )
        with self.assertRaises(MinimumGuaranteeError):
            report.assert_feasible()


class TestInputValidation(unittest.TestCase):
    def test_duplicate_link_id_rejected(self):
        with self.assertRaises(ValueError):
            AllocationEngine([L("X", 1), L("X", 2)], [])

    def test_duplicate_flow_id_rejected(self):
        with self.assertRaises(ValueError):
            AllocationEngine(
                [L("X", 10)],
                [F("f", ["X"]), F("f", ["X"])],
            )

    def test_unknown_link_in_path_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            compute_allocation([L("L1", 10)], [F("f", ["L1", "L9"])])
        self.assertIn("L9", str(ctx.exception))

    def test_empty_path_rejected(self):
        with self.assertRaises(ValueError):
            Flow("f", [], weight=1)

    def test_negative_weight_rejected(self):
        with self.assertRaises(ValueError):
            Flow("f", ["L"], weight=0)
        with self.assertRaises(ValueError):
            Flow("f", ["L"], weight=-2)

    def test_negative_min_rate_rejected(self):
        with self.assertRaises(ValueError):
            Flow("f", ["L"], weight=1, min_rate=-1)

    def test_cap_below_min_rejected(self):
        with self.assertRaises(ValueError):
            Flow("f", ["L"], weight=1, min_rate=5, max_rate=4)

    def test_negative_capacity_rejected(self):
        with self.assertRaises(ValueError):
            Link("L", -1)

    def test_bad_rational_string_rejected(self):
        with self.assertRaises(ValueError):
            Link("L", "not-a-number")
        with self.assertRaises(ValueError):
            Flow("f", ["L"], weight="1/0")

    def test_non_link_and_non_flow_types_rejected(self):
        with self.assertRaises(TypeError):
            AllocationEngine([("L", 1)], [])
        with self.assertRaises(TypeError):
            AllocationEngine([L("L", 1)], [object()])

    def test_to_fraction_accepts_supported_inputs(self):
        self.assertEqual(to_fraction(3), Fraction(3))
        self.assertEqual(to_fraction("1/3"), Fraction(1, 3))
        self.assertEqual(to_fraction("0.25"), Fraction(1, 4))
        self.assertEqual(to_fraction(Fraction(2, 5)), Fraction(2, 5))
        self.assertEqual(to_fraction(0.1), Fraction(1, 10))
        with self.assertRaises(TypeError):
            to_fraction(["x"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
