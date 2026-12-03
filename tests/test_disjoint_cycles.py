"""同一批候选里多个封闭环：独立切分、独立核对、独立结论。"""

import unittest

from cycle_gc import (
    CycleCollector,
    HoldSource,
    ObjectId,
    ReferenceBus,
)


class DisjointCycleTests(unittest.TestCase):
    def _two_disjoint_cycles(
        self,
    ) -> tuple[ReferenceBus, list[ObjectId], list[ObjectId]]:
        bus = ReferenceBus()
        ring1 = [ObjectId("s1", "a"), ObjectId("s1", "b")]
        ring2 = [ObjectId("s2", "c"), ObjectId("s2", "d")]
        for node in ring1 + ring2:
            bus.register(node)
        bus.connect(ring1[0], ring1[1])
        bus.connect(ring1[1], ring1[0])
        bus.connect(ring2[0], ring2[1])
        bus.connect(ring2[1], ring2[0])
        return bus, ring1, ring2

    def test_two_cycles_split_into_components(self) -> None:
        bus, ring1, ring2 = self._two_disjoint_cycles()
        report = CycleCollector(bus).start_round().analyze(ring1 + ring2)
        self.assertEqual(len(report.garbage_components), 2)
        component_sets = [set(c) for c in report.garbage_components]
        self.assertIn(set(ring1), component_sets)
        self.assertIn(set(ring2), component_sets)

    def test_both_cycles_reclaimed_together(self) -> None:
        bus, ring1, ring2 = self._two_disjoint_cycles()
        result = CycleCollector(bus).collect(ring1 + ring2)
        self.assertEqual(set(result.reclaimed), set(ring1) | set(ring2))

    def test_one_cycle_protected_other_reclaimed(self) -> None:
        """一个环被根保护、另一个环是垃圾，结论互不干扰。"""
        bus, ring1, ring2 = self._two_disjoint_cycles()
        bus.add_root(ring1[0])

        result = CycleCollector(bus).collect(ring1 + ring2)
        self.assertEqual(set(result.reclaimed), set(ring2))
        self.assertEqual(set(result.retained), set(ring1))
        self.assertIn(
            HoldSource.ROOT, result.retained[ring1[0]].direct_sources
        )
        self.assertEqual(result.aborted, ())

    def test_mutation_on_one_cycle_aborts_only_that_cycle(self) -> None:
        """试删期间只动环1：环1作废，环2仍独立回收。"""
        bus, ring1, ring2 = self._two_disjoint_cycles()
        round_ = CycleCollector(bus).start_round()
        round_.analyze(ring1 + ring2)

        # 只给环1临时接回根
        bus.add_root(ring1[0])

        result = round_.finalize()
        self.assertEqual(set(result.reclaimed), set(ring2))
        self.assertEqual(len(result.aborted), 1)
        self.assertEqual(set(result.aborted[0].members), set(ring1))
        # 环2涉及的 s2 版本核对通过
        self.assertEqual(result.versions_checked["s2"], round_.snapshot.versions["s2"])
        # 被作废的环1原样保留
        self.assertTrue(all(bus.exists(obj) for obj in ring1))

    def test_shared_service_cycles_are_still_independent_components(self) -> None:
        """两个环共用同一服务但对象不连通：分量独立，服务变化会同时牵连。"""
        bus = ReferenceBus()
        a, b, c, d = (
            ObjectId("shared", "a"),
            ObjectId("shared", "b"),
            ObjectId("shared", "c"),
            ObjectId("other", "d"),
        )
        for node in (a, b, c, d):
            bus.register(node)
        bus.connect(a, b)
        bus.connect(b, a)
        bus.connect(c, d)
        bus.connect(d, c)

        report = CycleCollector(bus).start_round().analyze([a, b, c, d])
        self.assertEqual(len(report.garbage_components), 2)

        # 改动 shared 服务：两个分量涉及服务都包含 shared，全部保守作废
        round_ = CycleCollector(bus).start_round()
        round_.analyze([a, b, c, d])
        bus.disconnect(a, b)
        result = round_.finalize()
        self.assertEqual(result.reclaimed, ())
        self.assertEqual(len(result.aborted), 2)

    def test_three_disjoint_cycles_mixed_outcomes(self) -> None:
        """三环同批：一个根保护、一个试删期被改、一个安静回收。"""
        bus = ReferenceBus()
        rings: list[list[ObjectId]] = []
        for idx in range(3):
            x = ObjectId(f"s{idx}", "x")
            y = ObjectId(f"s{idx}", "y")
            bus.register(x)
            bus.register(y)
            bus.connect(x, y)
            bus.connect(y, x)
            rings.append([x, y])

        bus.add_root(rings[0][0])  # 环0 静态受保护
        round_ = CycleCollector(bus).start_round()
        flat = [node for ring in rings for node in ring]
        round_.analyze(flat)
        # 试删期间只动环1
        keeper = ObjectId("s1", "keeper")
        bus.register(keeper, root=True)
        bus.connect(keeper, rings[1][1])

        result = round_.finalize()
        self.assertEqual(set(result.reclaimed), set(rings[2]))
        self.assertEqual(set(result.retained), set(rings[0]))
        self.assertEqual(len(result.aborted), 1)
        self.assertEqual(set(result.aborted[0].members), set(rings[1]))


if __name__ == "__main__":
    unittest.main()
