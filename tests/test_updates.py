"""单链路容量更新与重新计算测试：状态引擎、扩容/缩容、与全新求解一致性。"""

import os
import sys
import unittest
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wmmf import AllocationEngine, Flow, Link, compute_allocation  # noqa: E402


class TestLinkCapacityUpdate(unittest.TestCase):
    def test_release_shared_link_does_not_speed_capped_flow(self):
        # 题面关键交错：f1 被自身上限 4 冻结，f2 被共享链路 L 冻结。
        engine = AllocationEngine(
            [Link("L", 10)],
            [
                Flow("f1", ["L"], weight=1, min_rate=0, max_rate=4),
                Flow("f2", ["L"], weight=1, min_rate=0, max_rate=100),
            ],
        )
        before = engine.solve()
        self.assertEqual(before.rate_of("f1"), Fraction(4))
        self.assertEqual(before.rate_of("f2"), Fraction(6))
        self.assertEqual(before.allocation_of("f1").frozen_by.kind, "cap")

        after = engine.update_link_capacity("L", 20)
        # 扩容后 f1 仍被上限钉在 4（虽然它经过被扩容的 L）；
        # 只有真正受 L 瓶颈约束的 f2 从 6 升到 16。
        self.assertEqual(after.rate_of("f1"), Fraction(4))
        self.assertEqual(after.rate_of("f2"), Fraction(16))
        self.assertEqual(after.allocation_of("f1").frozen_by.kind, "cap")
        self.assertEqual(after.allocation_of("f2").frozen_by.target, "L")
        self.assertEqual(after.link_loads["L"], Fraction(20))
        self.assertIs(engine.last_result, after)

    def test_release_one_link_does_not_speed_flow_bottlenecked_elsewhere(self):
        # 双链路交错拓扑：释放 L1 后，经过 L1 但被 L2 瓶颈限制的 A 不变。
        engine = AllocationEngine(
            [Link("L1", 10), Link("L2", 10)],
            [
                Flow("A", ["L1", "L2"], weight=1, max_rate=100),
                Flow("B", ["L1"], weight=1, max_rate=100),
                Flow("C", ["L2"], weight=1, max_rate=100),
            ],
        )
        initial = engine.solve()
        self.assertEqual(initial.rate_of("A"), Fraction(5))
        self.assertEqual(initial.rate_of("B"), Fraction(5))

        grown_l1 = engine.update_link_capacity("L1", 20)
        self.assertEqual(grown_l1.rate_of("A"), Fraction(5))  # 仍受 L2
        self.assertEqual(
            grown_l1.allocation_of("A").bottleneck_links, ("L2",)
        )
        self.assertEqual(grown_l1.rate_of("B"), Fraction(15))  # B 受益
        self.assertEqual(grown_l1.rate_of("C"), Fraction(5))

        # 再释放 L2，A 才加速到 10；此时 L1/L2 并列饱和同水位。
        grown_both = engine.update_link_capacity("L2", 20)
        self.assertEqual(grown_both.rate_of("A"), Fraction(10))
        self.assertEqual(grown_both.rate_of("B"), Fraction(10))
        self.assertEqual(grown_both.rate_of("C"), Fraction(10))
        self.assertEqual(
            {a.water_level for a in grown_both.allocations.values()},
            {Fraction(10)},
        )

    def test_update_back_restores_original_allocation(self):
        links = [Link("L", 10)]
        flows = [
            Flow("f1", ["L"], weight=2, max_rate=100),
            Flow("f2", ["L"], weight=3, max_rate=100),
        ]
        engine = AllocationEngine(links, flows)
        original = engine.solve()
        original_rates = {fid: a.rate for fid, a in original.allocations.items()}

        engine.update_link_capacity("L", 7)
        self.assertEqual(
            engine.last_result.rate_of("f1"), Fraction(14, 5)
        )  # λ=7/5, r1=2λ=14/5
        engine.update_link_capacity("L", 10)
        restored = engine.last_result
        self.assertEqual(
            {fid: a.rate for fid, a in restored.allocations.items()},
            original_rates,
        )

    def test_shrink_below_minimums_reports_overload_then_recover(self):
        engine = AllocationEngine(
            [Link("L", 10), Link("X", 10)],
            [
                Flow("a", ["L"], weight=1, min_rate=4, max_rate=10),
                Flow("b", ["L"], weight=1, min_rate=4, max_rate=10),
                Flow("c", ["X"], weight=1, min_rate=1, max_rate=10),
            ],
        )
        ok = engine.solve()
        self.assertTrue(ok.feasible)
        # L 的最低保证需求为 8；把容量缩到 5 -> 超额 3。
        bad = engine.update_link_capacity("L", 5)
        self.assertFalse(bad.feasible)
        self.assertEqual(bad.overloaded_links, ("L",))
        v = bad.violations[0]
        self.assertEqual(v.required_minimum, Fraction(8))
        self.assertEqual(v.excess, Fraction(3))
        # 另一条链路 X 不受影响，且结果中没有任何流分配。
        self.assertEqual(bad.allocations, {})
        # 恢复容量后重新可行：最低保证 4+4=8，剩余 2 按等权平分，
        # 故 a/b 各得 4+1=5，链路 L 恰好饱和在 10。
        recovered = engine.update_link_capacity("L", 10)
        self.assertTrue(recovered.feasible)
        self.assertEqual(recovered.rate_of("a"), Fraction(5))
        self.assertEqual(recovered.rate_of("b"), Fraction(5))
        self.assertEqual(recovered.link_loads["L"], Fraction(10))

    def test_update_unknown_link_raises_keyerror(self):
        engine = AllocationEngine([Link("L", 10)], [])
        with self.assertRaises(KeyError):
            engine.update_link_capacity("ghost", 5)

    def test_update_rejects_negative_capacity(self):
        engine = AllocationEngine([Link("L", 10)], [])
        with self.assertRaises(ValueError):
            engine.update_link_capacity("L", -1)
        # 失败的更新不应破坏既有状态
        self.assertEqual(engine.links["L"].capacity, Fraction(10))
        self.assertIsNone(engine.last_result)

    def test_update_accepts_rational_string(self):
        engine = AllocationEngine(
            [Link("L", 1)],
            [Flow("f", ["L"], weight=1, max_rate=10)],
        )
        result = engine.update_link_capacity("L", "3/2")
        self.assertEqual(engine.links["L"].capacity, Fraction(3, 2))
        self.assertEqual(result.rate_of("f"), Fraction(3, 2))

    def test_stateful_update_matches_fresh_solve(self):
        # 多次随机风格的容量变更后，引擎结果必须与用当前定义全新求解一致。
        engine = AllocationEngine(
            [Link("L1", 10), Link("L2", 10), Link("L3", 5)],
            [
                Flow("a", ["L1", "L2"], weight=1, min_rate=1, max_rate=20),
                Flow("b", ["L1"], weight=2, min_rate=0, max_rate=30),
                Flow("c", ["L2", "L3"], weight=1, min_rate=2, max_rate=20),
                Flow("d", ["L3"], weight=1, min_rate=0, max_rate=8),
            ],
        )
        engine.solve()
        changes = [("L1", 4), ("L2", 12), ("L3", 0), ("L1", 18),
                   ("L2", 6), ("L3", 9), ("L1", 10), ("L2", 10)]
        for lid, cap in changes:
            current = engine.update_link_capacity(lid, cap)
            fresh = compute_allocation(
                list(engine.links.values()), list(engine.flows.values())
            )
            self.assertEqual(current.feasible, fresh.feasible, msg=(lid, cap))
            if current.feasible:
                self.assertEqual(
                    {fid: a.rate for fid, a in current.allocations.items()},
                    {fid: a.rate for fid, a in fresh.allocations.items()},
                    msg=f"rates mismatch after {lid}={cap}",
                )
                self.assertEqual(
                    {fid: a.water_level for fid, a in
                     current.allocations.items()},
                    {fid: a.water_level for fid, a in
                     fresh.allocations.items()},
                    msg=f"levels mismatch after {lid}={cap}",
                )
            else:
                self.assertEqual(
                    current.overloaded_links, fresh.overloaded_links
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
