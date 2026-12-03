"""在途消息保护、确认送达与重传幂等。"""

import unittest

from cycle_gc import (
    CycleCollector,
    DuplicateMessageError,
    HoldSource,
    MessageState,
    ObjectId,
    ReferenceBus,
    UnknownMessageError,
)


class InFlightMessageTests(unittest.TestCase):
    def build_cycle(self) -> tuple[ReferenceBus, ObjectId, ObjectId]:
        bus = ReferenceBus()
        a = ObjectId("svc", "a")
        b = ObjectId("svc2", "b")
        bus.register(a)
        bus.register(b)
        bus.connect(a, b)
        bus.connect(b, a)
        return bus, a, b

    def test_in_flight_message_holds_target(self) -> None:
        """发出到确认之间，在途句柄仍算发送方持有 b。"""
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender, root=True)
        bus.send_message("m1", sender, b)

        result = CycleCollector(bus).collect([a, b])
        self.assertEqual(result.reclaimed, ())
        self.assertIn(HoldSource.IN_FLIGHT, result.retained[b].direct_sources)
        chain = next(
            c
            for c in result.retained[b].chains
            if c.source is HoldSource.IN_FLIGHT
        )
        self.assertEqual(chain.mid, "m1")
        self.assertEqual(chain.origin, sender)
        # a 被受保护的 b 间接保留
        self.assertTrue(
            any(
                c.source is HoldSource.RETAINED_PEER
                for c in result.retained[a].chains
            )
        )

    def test_acknowledgement_converts_hold_and_allows_reclaim(self) -> None:
        """确认后在途保护消失；已投递持有落到环外仍存活的 sender 上。

        本用例额外断开 sender 与环的关联，使确认物化的边成为唯一外部
        持有——再断开它后环即可回收。
        """
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender)  # 非根
        bus.send_message("m1", sender, b)

        # 在途：环被保护
        mid_result = CycleCollector(bus).collect([a, b])
        self.assertEqual(mid_result.reclaimed, ())

        bus.acknowledge("m1")
        self.assertIs(bus.message_state("m1"), MessageState.ACKED)
        # 确认物化了 sender -> b 的边，环仍被外部持有
        ack_result = CycleCollector(bus).collect([a, b])
        self.assertEqual(ack_result.reclaimed, ())
        self.assertIn(
            HoldSource.EXTERNAL_EDGE,
            ack_result.retained[b].direct_sources,
        )

        # 业务真正释放该引用后，环成为可回收垃圾
        bus.disconnect(sender, b)
        free_result = CycleCollector(bus).collect([a, b])
        self.assertEqual(set(free_result.reclaimed), {a, b})

    def test_retransmission_is_idempotent(self) -> None:
        """同一 mid 重传不产生第二条在途持有，计数不被放大。"""
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender, root=True)

        first = bus.send_message("m1", sender, b)
        version_after_first = bus.version_of("svc3")
        second = bus.send_message("m1", sender, b)  # 重传
        self.assertEqual(first, second)
        # 重传不推进版本、不新增消息
        self.assertEqual(bus.version_of("svc3"), version_after_first)
        self.assertEqual(len(bus.messages()), 1)

        result = CycleCollector(bus).collect([a, b])
        in_flight_chains = [
            c
            for c in result.retained[b].chains
            if c.source is HoldSource.IN_FLIGHT
        ]
        self.assertEqual(len(in_flight_chains), 1)

    def test_retransmission_with_different_payload_rejected(self) -> None:
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        other = ObjectId("svc3", "other")
        bus.register(sender, root=True)
        bus.register(other, root=True)
        bus.send_message("m1", sender, b)
        with self.assertRaises(DuplicateMessageError):
            bus.send_message("m1", sender, a)
        with self.assertRaises(DuplicateMessageError):
            bus.send_message("m1", other, b)

    def test_duplicate_acknowledge_is_idempotent(self) -> None:
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender, root=True)
        bus.send_message("m1", sender, b)
        first = bus.acknowledge("m1")
        second = bus.acknowledge("m1")
        self.assertEqual(first, second)
        self.assertIs(bus.message_state("m1"), MessageState.ACKED)

    def test_ack_unknown_message_raises(self) -> None:
        bus = ReferenceBus()
        with self.assertRaises(UnknownMessageError):
            bus.acknowledge("nope")

    def test_late_retransmission_after_ack_keeps_acked_state(self) -> None:
        """已确认后迟到的重传不得把消息拉回在途状态。"""
        bus, a, b = self.build_cycle()
        sender = ObjectId("svc3", "sender")
        bus.register(sender)
        bus.send_message("m1", sender, b)
        bus.acknowledge("m1")
        bus.disconnect(sender, b)

        stale = bus.send_message("m1", sender, b)  # 迟到重传
        self.assertIs(stale.state, MessageState.ACKED)
        # 快照里不应出现该在途保护，环可回收
        result = CycleCollector(bus).collect([a, b])
        self.assertEqual(set(result.reclaimed), {a, b})

    def test_in_flight_between_candidate_services(self) -> None:
        """在途消息发送方本身也在候选集合内时，属于候选内部保护。

        a 发出携带 b 句柄的在途消息：发送方 a 仍持有 b，效果等同内部
        边，环仍可整体回收（没有任何外部保护）。
        """
        bus, a, b = self.build_cycle()
        bus.send_message("m1", a, b)  # 候选内部的在途传递
        report = CycleCollector(bus).start_round().analyze([a, b])
        # 在途发送方在候选内，不构成外部持有
        self.assertEqual(report.external_holds[b], 0)
        self.assertEqual(set(report.garbage), {a, b})


if __name__ == "__main__":
    unittest.main()
