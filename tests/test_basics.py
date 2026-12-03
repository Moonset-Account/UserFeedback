"""基础场景：跨服务互握回调环的识别与回收、根与外部边保护。"""

import unittest

from cycle_gc import (
    CollectionRound,
    CycleCollector,
    HoldSource,
    ObjectId,
    ReferenceBus,
    RoundPhase,
    UnknownObjectError,
)


def make_two_service_cycle() -> tuple[ReferenceBus, ObjectId, ObjectId]:
    """构造两个服务互握回调的环：svc/a -> svc2/b -> svc/a。"""
    bus = ReferenceBus()
    a = ObjectId("svc", "a")
    b = ObjectId("svc2", "b")
    bus.register(a)
    bus.register(b)
    bus.connect(a, b)
    bus.connect(b, a)
    return bus, a, b


class BasicCycleTests(unittest.TestCase):
    def test_two_service_cycle_is_reclaimed(self) -> None:
        bus, a, b = make_two_service_cycle()
        result = CycleCollector(bus).collect([a, b])

        self.assertEqual(set(result.reclaimed), {a, b})
        self.assertEqual(result.retained, {})
        self.assertEqual(result.aborted, ())
        # 回收后总线不再持有对象
        self.assertFalse(bus.exists(a))
        self.assertFalse(bus.exists(b))

    def test_internal_holds_are_deducted_first(self) -> None:
        """候选间内部引用先被扣掉：环上每个对象内部持有为 1、外部为 0。"""
        bus, a, b = make_two_service_cycle()
        round_ = CycleCollector(bus).start_round()
        report = round_.analyze([a, b])

        self.assertEqual(report.internal_holds[a], 1)
        self.assertEqual(report.internal_holds[b], 1)
        self.assertEqual(report.external_holds[a], 0)
        self.assertEqual(report.external_holds[b], 0)
        self.assertEqual(set(report.garbage), {a, b})
        # 一个无向连通分量，即这一个封闭环
        self.assertEqual(len(report.garbage_components), 1)

    def test_root_handle_protects_when_set_before_round(self) -> None:
        bus, a, b = make_two_service_cycle()
        bus.add_root(a)  # a 被服务根句柄持有

        result = CycleCollector(bus).collect([a, b])
        self.assertEqual(result.reclaimed, ())
        self.assertIn(a, result.retained)
        self.assertIn(b, result.retained)
        # a 是直接根保护；b 通过受保护的 a 沿内部边被保留
        self.assertIn(HoldSource.ROOT, result.retained[a].direct_sources)
        b_sources = [chain.source for chain in result.retained[b].chains]
        self.assertIn(HoldSource.RETAINED_PEER, b_sources)
        # 证据链 b 的经由路径为 a
        b_indirect = next(
            chain
            for chain in result.retained[b].chains
            if chain.source is HoldSource.RETAINED_PEER
        )
        self.assertEqual(b_indirect.via, (a,))

    def test_external_edge_protects_closure(self) -> None:
        bus, a, b = make_two_service_cycle()
        keeper = ObjectId("svc3", "keeper")
        bus.register(keeper, root=True)
        bus.connect(keeper, b)  # 环外对象持有 b

        result = CycleCollector(bus).collect([a, b])
        self.assertEqual(result.reclaimed, ())
        self.assertIn(
            HoldSource.EXTERNAL_EDGE, result.retained[b].direct_sources
        )
        # a 经由 b 间接保留
        self.assertTrue(
            any(
                chain.source is HoldSource.RETAINED_PEER and chain.via == (b,)
                for chain in result.retained[a].chains
            )
        )

    def test_three_node_cycle_across_three_services(self) -> None:
        bus = ReferenceBus()
        nodes = [ObjectId(f"s{i}", f"o{i}") for i in range(3)]
        for node in nodes:
            bus.register(node)
        for i in range(3):
            bus.connect(nodes[i], nodes[(i + 1) % 3])

        result = CycleCollector(bus).collect(nodes)
        self.assertEqual(set(result.reclaimed), set(nodes))

    def test_partial_candidate_still_sees_external_edge(self) -> None:
        """只把环的一部分选为候选时，环内另一对象的边成为候选外部边。"""
        bus, a, b = make_two_service_cycle()
        result = CycleCollector(bus).collect([a])  # 只候选 a

        self.assertEqual(result.reclaimed, ())
        self.assertIn(
            HoldSource.EXTERNAL_EDGE, result.retained[a].direct_sources
        )

    def test_unknown_candidate_raises(self) -> None:
        bus = ReferenceBus()
        ghost = ObjectId("svc", "ghost")
        round_ = CycleCollector(bus).start_round()
        with self.assertRaises(UnknownObjectError):
            round_.analyze([ghost])

    def test_stepwise_round_phases(self) -> None:
        bus, a, b = make_two_service_cycle()
        collector = CycleCollector(bus)
        round_ = collector.start_round()
        self.assertIs(round_.phase, RoundPhase.CREATED)
        self.assertIsNone(round_.report)

        report = round_.analyze([a, b])
        self.assertIs(round_.phase, RoundPhase.ANALYZED)
        self.assertIs(round_.report, report)

        result = round_.finalize()
        self.assertIs(round_.phase, RoundPhase.FINALIZED)
        self.assertIs(round_.result, result)
        self.assertEqual(result.round_id, round_.round_id)

        # 终判不可重复，分析也不可重来
        with self.assertRaises(Exception):
            round_.finalize()
        with self.assertRaises(Exception):
            round_.analyze([a, b])

    def test_round_ids_increment(self) -> None:
        bus, a, b = make_two_service_cycle()
        collector = CycleCollector(bus)
        r1 = collector.start_round()
        r2 = collector.start_round()
        self.assertEqual(r2.round_id, r1.round_id + 1)

    def test_release_removes_edges_and_roots(self) -> None:
        bus, a, b = make_two_service_cycle()
        bus.add_root(a)
        bus.drop_root(a)
        CycleCollector(bus).collect([a, b])
        # 释放后对象、边全部清空
        self.assertEqual(bus.objects, frozenset())
        self.assertEqual(bus.roots, frozenset())


if __name__ == "__main__":
    unittest.main()
