"""边界场景：空候选、无环 DAG、自环与混合结构。"""

import unittest

from cycle_gc import (
    CycleCollector,
    HoldSource,
    ObjectId,
    ReferenceBus,
)


class EdgeCaseTests(unittest.TestCase):
    def test_empty_candidates_is_noop(self) -> None:
        bus = ReferenceBus()
        result = CycleCollector(bus).collect([])
        self.assertEqual(result.reclaimed, ())
        self.assertEqual(result.retained, {})
        self.assertEqual(result.aborted, ())

    def test_single_acyclic_object_without_root_is_reclaimed(self) -> None:
        """没有任何持有的孤立对象：内部/外部持有均为 0，可释放。"""
        bus = ReferenceBus()
        lone = ObjectId("svc", "lone")
        bus.register(lone)
        result = CycleCollector(bus).collect([lone])
        self.assertEqual(set(result.reclaimed), {lone})

    def test_dag_is_protected_by_external_edges(self) -> None:
        """无环结构：链尾被候选外对象持有时整链保留，外部边撤离后回收。"""
        bus = ReferenceBus()
        root = ObjectId("svc0", "root")
        x = ObjectId("svc1", "x")
        y = ObjectId("svc2", "y")
        bus.register(root, root=True)
        bus.register(x)
        bus.register(y)
        bus.connect(root, x)
        bus.connect(x, y)

        result = CycleCollector(bus).collect([x, y])
        self.assertEqual(result.reclaimed, ())
        self.assertIn(
            HoldSource.EXTERNAL_EDGE, result.retained[x].direct_sources
        )
        self.assertTrue(
            any(
                c.source is HoldSource.RETAINED_PEER and c.via == (x,)
                for c in result.retained[y].chains
            )
        )

        # 外部边撤离，链整体成为垃圾
        bus.disconnect(root, x)
        again = CycleCollector(bus).collect([x, y])
        self.assertEqual(set(again.reclaimed), {x, y})

    def test_self_loop_is_reclaimed(self) -> None:
        """自环（对象持有自己）在无外部保护时同样可回收。"""
        bus = ReferenceBus()
        node = ObjectId("svc", "node")
        bus.register(node)
        bus.connect(node, node)

        report = CycleCollector(bus).start_round().analyze([node])
        self.assertEqual(report.internal_holds[node], 1)
        self.assertEqual(report.external_holds[node], 0)
        result = CycleCollector(bus).collect([node])
        self.assertEqual(set(result.reclaimed), {node})

    def test_cycle_with_tail_is_reclaimed_together(self) -> None:
        """环 + 环内对象指向的尾部对象：无外部保护时一并释放。"""
        bus = ReferenceBus()
        a = ObjectId("s1", "a")
        b = ObjectId("s2", "b")
        tail = ObjectId("s3", "tail")
        for node in (a, b, tail):
            bus.register(node)
        bus.connect(a, b)
        bus.connect(b, a)
        bus.connect(a, tail)  # 环上对象持有尾部

        result = CycleCollector(bus).collect([a, b, tail])
        self.assertEqual(set(result.reclaimed), {a, b, tail})
        self.assertEqual(len(result.aborted), 0)

    def test_tail_growing_external_edge_keeps_whole_closure(self) -> None:
        """尾部对象被环外持有时，保护沿入边语义不反向传播到环。

        边方向是 a -> tail：tail 受保护并不会让持有它的 a 存活，因此
        环仍可回收，只剩 tail 被保留。这验证传播严格沿出边方向。
        """
        bus = ReferenceBus()
        a = ObjectId("s1", "a")
        b = ObjectId("s2", "b")
        tail = ObjectId("s3", "tail")
        keeper = ObjectId("s4", "keeper")
        for node in (a, b, tail):
            bus.register(node)
        bus.register(keeper, root=True)
        bus.connect(a, b)
        bus.connect(b, a)
        bus.connect(a, tail)
        bus.connect(keeper, tail)

        result = CycleCollector(bus).collect([a, b, tail])
        self.assertEqual(set(result.reclaimed), {a, b})
        self.assertEqual(set(result.retained), {tail})
        self.assertIn(
            HoldSource.EXTERNAL_EDGE, result.retained[tail].direct_sources
        )

    def test_reclaim_cleans_related_messages(self) -> None:
        """回收对象时，与其相关的在途消息一并清理，不残留悬挂持有。"""
        bus = ReferenceBus()
        a = ObjectId("s1", "a")
        b = ObjectId("s2", "b")
        sender = ObjectId("s3", "sender")
        for node in (a, b, sender):
            bus.register(node)
        bus.connect(a, b)
        bus.connect(b, a)
        # sender 已确认投递后断开，消息记录仍在（acked）
        bus.send_message("m1", sender, b)
        bus.acknowledge("m1")
        bus.disconnect(sender, b)

        CycleCollector(bus).collect([a, b])
        self.assertFalse(bus.exists(a))
        # 涉及被释放对象 b 的消息被清理
        self.assertIsNone(bus.message_state("m1"))


if __name__ == "__main__":
    unittest.main()
