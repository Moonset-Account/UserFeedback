"""加权最大最小水填充：正常场景、有理数精确性、边界与并列/交错情形。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wmmf import AllocationEngine, Flow, Link, compute_allocation  # noqa: E402


def make(links, flows):
    return compute_allocation(links, flows)


class TestSingleLinkWaterFill(unittest.TestCase):
    def test_equal_weights_equal_share(self):
        r = make(
            [Link("L", 10)],
            [
                Flow("a", ["L"], weight=1, max_rate=100),
                Flow("b", ["L"], weight=1, max_rate=100),
            ],
        )
        self.assertTrue(r.feasible)
        self.assertEqual(r.rate_of("a"), Fraction(5))
        self.assertEqual(r.rate_of("b"), Fraction(5))
        for fid in ("a", "b"):
            a = r.allocation_of(fid)
            self.assertIsInstance(a.rate, Fraction)
            self.assertEqual(a.water_level, Fraction(5))
            self.assertEqual(a.frozen_by.kind, "link")
            self.assertEqual(a.frozen_by.target, "L")
        self.assertEqual(r.link_loads["L"], Fraction(10))
        self.assertEqual(r.residual_capacity["L"], Fraction(0))
        self.assertEqual(r.saturated_links, ("L",))

    def test_weighted_share_exact_rational(self):
        r = make(
            [Link("L", 10)],
            [
                Flow("f1", ["L"], weight=1, max_rate=100),
                Flow("f2", ["L"], weight=2, max_rate=100),
            ],
        )
        # λ = 10 / (1+2) = 10/3；r1 = 1*λ = 10/3，r2 = 2*λ = 20/3
        self.assertEqual(r.rate_of("f1"), Fraction(10, 3))
        self.assertEqual(r.rate_of("f2"), Fraction(20, 3))
        self.assertEqual(r.allocation_of("f1").water_level, Fraction(10, 3))
        self.assertEqual(r.allocation_of("f2").water_level, Fraction(10, 3))
        self.assertEqual(r.link_loads["L"], Fraction(10))

    def test_minimum_guarantee_plus_equal_surplus(self):
        r = make(
            [Link("L", 10)],
            [
                Flow("m1", ["L"], weight=1, min_rate=2, max_rate=100),
                Flow("m2", ["L"], weight=1, min_rate=3, max_rate=100),
            ],
        )
        # 余量 10-5=5，等权各 5/2
        self.assertEqual(r.rate_of("m1"), Fraction(2) + Fraction(5, 2))
        self.assertEqual(r.rate_of("m1"), Fraction(9, 2))
        self.assertEqual(r.rate_of("m2"), Fraction(3) + Fraction(5, 2))
        self.assertEqual(r.rate_of("m2"), Fraction(11, 2))
        self.assertEqual(r.allocation_of("m1").surplus, Fraction(5, 2))
        self.assertEqual(r.allocation_of("m2").surplus, Fraction(5, 2))
        self.assertEqual(r.link_loads["L"], Fraction(10))

    def test_weighted_with_minimums(self):
        r = make(
            [Link("L", 12)],
            [
                Flow("f1", ["L"], weight=1, min_rate=1, max_rate=100),
                Flow("f2", ["L"], weight=2, min_rate=2, max_rate=100),
            ],
        )
        # 最低负载 3，余量 9；权重和 3 -> λ=3
        self.assertEqual(r.rate_of("f1"), Fraction(4))   # 1 + 1*3
        self.assertEqual(r.rate_of("f2"), Fraction(8))   # 2 + 2*3
        self.assertEqual(r.link_loads["L"], Fraction(12))

    def test_fractional_capacity_and_weights(self):
        r = make(
            [Link("L", "9/2")],
            [
                Flow("a", ["L"], weight="1/2", min_rate="1/4", max_rate="10"),
                Flow("b", ["L"], weight="3/2", min_rate="1/4", max_rate="10"),
            ],
        )
        # 最低负载 1/2，剩余 4；权重和 2 -> λ=2
        # x_a = (1/2)*2 = 1 -> r_a = 1/4 + 1 = 5/4
        # x_b = (3/2)*2 = 3 -> r_b = 1/4 + 3 = 13/4
        self.assertEqual(r.rate_of("a"), Fraction(5, 4))
        self.assertEqual(r.rate_of("b"), Fraction(13, 4))
        self.assertEqual(r.link_loads["L"], Fraction(9, 2))


class TestCapAndBoundary(unittest.TestCase):
    def test_cap_freezes_flow_then_remainder_redistributed(self):
        r = make(
            [Link("L", 10)],
            [
                Flow("f1", ["L"], weight=1, min_rate=0, max_rate=4),
                Flow("f2", ["L"], weight=1, min_rate=0, max_rate=100),
            ],
        )
        a1 = r.allocation_of("f1")
        a2 = r.allocation_of("f2")
        self.assertEqual(r.rate_of("f1"), Fraction(4))
        self.assertTrue(a1.at_cap)
        self.assertEqual(a1.frozen_by.kind, "cap")
        self.assertEqual(a1.frozen_by.target, Fraction(4))
        self.assertEqual(a1.water_level, Fraction(4))
        # f1 冻结后 L 剩 6 全部给 f2
        self.assertEqual(r.rate_of("f2"), Fraction(6))
        self.assertFalse(a2.at_cap)
        self.assertEqual(a2.frozen_by.kind, "link")
        self.assertEqual(a2.frozen_by.target, "L")
        self.assertEqual(a2.water_level, Fraction(6))
        self.assertEqual(r.link_loads["L"], Fraction(10))

    def test_weighted_cap_event(self):
        r = make(
            [Link("L", 100)],
            [
                Flow("capped", ["L"], weight=2, min_rate=0, max_rate=5),
                Flow("free", ["L"], weight=1, min_rate=0, max_rate=1000),
            ],
        )
        # capped 的上限水位 5/2=2.5，远早于链路水位 100/3
        self.assertEqual(r.rate_of("capped"), Fraction(5))
        self.assertEqual(r.allocation_of("capped").water_level, Fraction(5, 2))
        self.assertTrue(r.allocation_of("capped").frozen_by.is_cap)
        # 剩余 95 给 free
        self.assertEqual(r.rate_of("free"), Fraction(95))
        self.assertEqual(r.allocation_of("free").frozen_by.target, "L")

    def test_cap_equals_min_freezes_at_level_zero(self):
        r = make(
            [Link("L", 10)],
            [
                Flow("locked", ["L"], weight=1, min_rate=3, max_rate=3),
                Flow("other", ["L"], weight=1, min_rate=0, max_rate=100),
            ],
        )
        self.assertEqual(r.rate_of("locked"), Fraction(3))
        self.assertTrue(r.allocation_of("locked").at_cap)
        self.assertEqual(r.allocation_of("locked").water_level, Fraction(0))
        self.assertEqual(r.rate_of("other"), Fraction(7))
        self.assertEqual(r.link_loads["L"], Fraction(10))

    def test_minimum_exactly_fills_link_freezes_at_zero(self):
        # 边界：某链路最低保证之和 == 容量；其上所有活跃流水位为 0。
        r = make(
            [Link("L", 6)],
            [
                Flow("heavy", ["L"], weight=1, min_rate=6, max_rate=10),
                Flow("light", ["L"], weight=1, min_rate=0, max_rate=10),
            ],
        )
        self.assertTrue(r.feasible)
        self.assertEqual(r.rate_of("heavy"), Fraction(6))
        self.assertEqual(r.rate_of("light"), Fraction(0))
        for fid in ("heavy", "light"):
            self.assertEqual(r.allocation_of(fid).water_level, Fraction(0))
            self.assertEqual(r.allocation_of(fid).frozen_by.kind, "link")
            self.assertEqual(r.allocation_of(fid).frozen_by.target, "L")
        self.assertEqual(r.saturated_links, ("L",))

    def test_zero_capacity_link_with_zero_minimums(self):
        r = make(
            [Link("Z", 0), Link("O", 10)],
            [
                Flow("z1", ["Z"], weight=1, max_rate=10),
                Flow("o1", ["O"], weight=1, max_rate=10),
            ],
        )
        self.assertEqual(r.rate_of("z1"), Fraction(0))
        self.assertEqual(r.allocation_of("z1").frozen_by.target, "Z")
        self.assertEqual(r.rate_of("o1"), Fraction(10))
        self.assertEqual(r.saturated_links, ("Z", "O"))

    def test_flow_without_explicit_cap_is_bottlenecked_by_path(self):
        r = make(
            [Link("L", 8)],
            [Flow("u", ["L"], weight=1, min_rate=0, max_rate=None)],
        )
        self.assertEqual(r.rate_of("u"), Fraction(8))
        self.assertIsNone(r.allocation_of("u").cap_rate)
        self.assertEqual(r.allocation_of("u").frozen_by.kind, "link")

    def test_unused_link_remains_unsaturated(self):
        r = make(
            [Link("used", 5), Link("idle", 100)],
            [Flow("f", ["used"], weight=1, max_rate=100)],
        )
        self.assertEqual(r.rate_of("f"), Fraction(5))
        self.assertEqual(r.residual_capacity["idle"], Fraction(100))
        self.assertEqual(r.saturated_links, ("used",))


class TestParallelAndInterleaving(unittest.TestCase):
    def test_parallel_saturation_all_flows_same_water_level(self):
        # 两条互不相交链路，事件水位都恰好为 5：
        # L1: 10/(1+1)=5；L2: 20/(2+2)=5。
        r = make(
            [Link("L1", 10), Link("L2", 20)],
            [
                Flow("a", ["L1"], weight=1, max_rate=100),
                Flow("b", ["L1"], weight=1, max_rate=100),
                Flow("c", ["L2"], weight=2, max_rate=100),
                Flow("d", ["L2"], weight=2, max_rate=100),
            ],
        )
        levels = {fid: r.allocation_of(fid).water_level for fid in
                  ("a", "b", "c", "d")}
        self.assertEqual(set(levels.values()), {Fraction(5)})
        self.assertEqual(
            {fid: r.rate_of(fid) for fid in ("a", "b", "c", "d")},
            {"a": Fraction(5), "b": Fraction(5),
             "c": Fraction(10), "d": Fraction(10)},
        )
        self.assertEqual(set(r.saturated_links), {"L1", "L2"})
        self.assertEqual(r.allocation_of("a").bottleneck_links, ("L1",))
        self.assertEqual(r.allocation_of("c").bottleneck_links, ("L2",))

    def test_simultaneous_cap_and_link_bind_at_same_level(self):
        # C=8，f1 上限 4（上限水位 4），链路水位 8/(1+1)=4：
        # 上限与链路在同一水位并列绑定。
        r = make(
            [Link("L", 8)],
            [
                Flow("f1", ["L"], weight=1, min_rate=0, max_rate=4),
                Flow("f2", ["L"], weight=1, min_rate=0, max_rate=100),
            ],
        )
        a1, a2 = r.allocation_of("f1"), r.allocation_of("f2")
        self.assertEqual(r.rate_of("f1"), Fraction(4))
        self.assertEqual(r.rate_of("f2"), Fraction(4))
        self.assertEqual(a1.water_level, Fraction(4))
        self.assertEqual(a2.water_level, Fraction(4))
        # f1 同时命中上限与饱和链路，两条约束都应记录
        kinds = {(c.kind, c.target) for c in a1.constraints}
        self.assertIn(("cap", Fraction(4)), kinds)
        self.assertIn(("link", "L"), kinds)
        # 首要冻结约束按设计取上限
        self.assertEqual(a1.frozen_by.kind, "cap")
        self.assertEqual(a1.bottleneck_links, ("L",))
        self.assertEqual(a2.bottleneck_links, ("L",))
        self.assertEqual(r.link_loads["L"], Fraction(8))

    def test_two_link_interleaving_bottleneck_propagation(self):
        # A 经过 L1+L2；B 只经过 L1；C 只经过 L2。
        links = [Link("L1", 10), Link("L2", 10)]
        flows = [
            Flow("A", ["L1", "L2"], weight=1, max_rate=100),
            Flow("B", ["L1"], weight=1, max_rate=100),
            Flow("C", ["L2"], weight=1, max_rate=100),
        ]
        r = make(links, flows)
        # 首轮两链路同时在 λ=5 饱和，三条流同水位 5。
        self.assertEqual(
            {fid: r.rate_of(fid) for fid in ("A", "B", "C")},
            {"A": Fraction(5), "B": Fraction(5), "C": Fraction(5)},
        )
        self.assertEqual(set(r.saturated_links), {"L1", "L2"})
        # A 同时被两条链路约束
        self.assertEqual(set(r.allocation_of("A").bottleneck_links),
                         {"L1", "L2"})

    def test_staggered_events_have_distinct_levels(self):
        # 事件错开：f1 先被小上限冻结，f2 再占剩余链路容量。
        r = make(
            [Link("L", 20)],
            [
                Flow("small", ["L"], weight=1, min_rate=0, max_rate=2),
                Flow("big", ["L"], weight=1, min_rate=0, max_rate=100),
            ],
        )
        self.assertEqual(r.allocation_of("small").water_level, Fraction(2))
        self.assertEqual(r.allocation_of("big").water_level, Fraction(18))
        self.assertEqual(r.rate_of("big"), Fraction(18))


class TestEmptyNetwork(unittest.TestCase):
    def test_no_flows_yields_empty_allocation_and_zero_load(self):
        r = compute_allocation([Link("L1", 10), Link("L2", 0)], [])
        self.assertTrue(r.feasible)
        self.assertEqual(r.allocations, {})
        self.assertEqual(r.link_loads, {"L1": Fraction(0), "L2": Fraction(0)})
        self.assertEqual(
            r.residual_capacity, {"L1": Fraction(10), "L2": Fraction(0)}
        )
        self.assertEqual(r.saturated_links, ("L2",))
        self.assertEqual(r.as_dict()["flows"], {})

    def test_engine_with_no_links_or_flows(self):
        engine = AllocationEngine([], [])
        r = engine.solve()
        self.assertTrue(r.feasible)
        self.assertEqual(len(r.allocations), 0)
        self.assertEqual(engine.check_minimum_guarantees().violations, ())


class TestResultSerialization(unittest.TestCase):
    def test_as_dict_uses_exact_string_rationals(self):
        r = make(
            [Link("L", 10)],
            [Flow("f", ["L"], weight=3, min_rate=1, max_rate=100)],
        )
        # λ = (10-1)/(3) = 3；r = 1 + 3*3 = 10
        d = r.as_dict()
        self.assertTrue(d["feasible"])
        self.assertEqual(d["flows"]["f"]["rate"], "10")
        self.assertEqual(d["flows"]["f"]["water_level"], "3")
        self.assertEqual(d["links"]["L"]["load"], "10")
        self.assertEqual(d["links"]["L"]["saturated"], True)

    def test_infeasible_as_dict_lists_violations(self):
        r = make([Link("P", 1)], [Flow("f", ["P"], weight=1, min_rate=2)])
        d = r.as_dict()
        self.assertFalse(d["feasible"])
        self.assertEqual(d["overloaded_links"], ["P"])
        self.assertEqual(d["violations"][0]["excess"], "1")
        self.assertEqual(d["flows"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
