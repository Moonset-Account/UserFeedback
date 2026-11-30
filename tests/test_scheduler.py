"""ForwardingScheduler 的单元测试（全部使用本地合成数据）。"""

import unittest

from forwarding_sim import (
    DECISION_AFTER_RECEIPT,
    DECISION_INITIAL,
    DECISION_STAY,
    DECISION_SWITCH,
    DrainReceipt,
    ForwardingScheduler,
    LinkSpec,
    Packet,
    POLICY_STAY,
    POLICY_WAIT,
    SelectorContext,
)
from forwarding_sim.scheduler import BLOCKED_NO_RECEIPT


def prefer(link_id: str):
    """构造一个总是选择指定链路的选择器（测试用）。"""

    def _selector(ctx: SelectorContext) -> str:
        if link_id in ctx.candidates:
            return link_id
        return ctx.candidates[0]

    return _selector


def first_then(other_link: str):
    """首包走候选中的第一条链路；之后的换链评估挑 ``other_link``。"""

    def _selector(ctx: SelectorContext) -> str:
        if ctx.current_link is None:
            return ctx.candidates[0]
        return other_link

    return _selector


class NarrativeReplayTest(unittest.TestCase):
    """题面轨迹：上一段走慢链路仍在途，下一段本可走空闲快链路。"""

    def setUp(self) -> None:
        # A：慢链路（延迟大）；B：空闲快链路。
        self.links = [
            LinkSpec("A-slow", capacity_per_tick=2, min_delay=8, max_delay=12),
            LinkSpec("B-fast", capacity_per_tick=2, min_delay=1, max_delay=2),
        ]

    def test_unsafe_switch_stays_on_slow_link(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3, selector=first_then("B-fast")
        )
        packets = [
            Packet("f", 0, 0),   # 首包 -> A，区间 [8, 12]
            Packet("f", 1, 5),   # 空闲 5 > 3，想换 B
        ]
        result = scheduler.simulate(packets)

        self.assertEqual(result.blocked, [])
        p0 = result.packet("f", 0)
        p1 = result.packet("f", 1)
        self.assertEqual(p0.link_id, "A-slow")
        self.assertEqual((p0.earliest_arrival, p0.latest_arrival), (8, 12))
        # B 在 tick 5 的最早到达 = 5+1 = 6 < 旧末包最晚到达 12 => 不安全，留 A。
        self.assertEqual(p1.link_id, "A-slow")
        self.assertEqual(p1.decision, DECISION_STAY)
        self.assertEqual(p1.departure_tick, 5)
        self.assertEqual((p1.earliest_arrival, p1.latest_arrival), (13, 17))

    def test_safe_switch_after_gap_uses_fast_link(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3, selector=first_then("B-fast")
        )
        packets = [
            Packet("f", 0, 0),   # A，最晚到达 12
            Packet("f", 1, 12),  # 空闲 12 > 3；B 最早到达 13 >= 12，安全
        ]
        result = scheduler.simulate(packets)

        p0 = result.packet("f", 0)
        p1 = result.packet("f", 1)
        self.assertEqual(p0.link_id, "A-slow")
        self.assertEqual(p1.link_id, "B-fast")
        self.assertEqual(p1.decision, DECISION_SWITCH)
        self.assertEqual(p1.departure_tick, 12)
        self.assertEqual((p1.earliest_arrival, p1.latest_arrival), (13, 14))

    def test_receipt_allows_otherwise_unsafe_switch(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_then("B-fast"),
        )
        packets = [
            Packet("f", 0, 0),  # A，最晚到达 12
            Packet("f", 1, 5),  # 换 B 不安全（6 < 12），挂起等回执
        ]
        # tick 8 收到 A 上本流排空到水位 0 的回执。
        receipts = [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=8)]
        result = scheduler.simulate(packets, receipts)

        self.assertEqual(result.blocked, [])
        p1 = result.packet("f", 1)
        self.assertEqual(p1.link_id, "B-fast")
        self.assertEqual(p1.decision, DECISION_AFTER_RECEIPT)
        # 回执在 tick 8 到达后才能发，出发拍 = max(8, 5) = 8。
        self.assertEqual(p1.departure_tick, 8)
        self.assertEqual((p1.earliest_arrival, p1.latest_arrival), (9, 10))

    def test_wait_without_receipt_blocks_packet(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_then("B-fast"),
        )
        packets = [Packet("f", 0, 0), Packet("f", 1, 5)]
        result = scheduler.simulate(packets)

        self.assertEqual(len(result.scheduled), 1)
        self.assertEqual(len(result.blocked), 1)
        blocked = result.blocked[0]
        self.assertEqual((blocked.flow_id, blocked.seq), ("f", 1))
        self.assertEqual(blocked.reason, BLOCKED_NO_RECEIPT)

    def test_stale_receipt_below_watermark_keeps_packet_waiting(self):
        # 回执水位低于已安排的最大序号，不算排空，包继续挂起。
        def selector(ctx: SelectorContext) -> str:
            if ctx.current_link is None:
                return "A-slow"
            # 只有 seq 2 想换到 B，seq 1 仍留 A。
            return "B-fast" if ctx.seq == 2 else "A-slow"

        scheduler = ForwardingScheduler(
            self.links, idle_threshold=0,
            switch_policy=POLICY_WAIT, selector=selector,
        )
        packets = [
            Packet("f", 0, 0),
            Packet("f", 1, 1),   # 走 A（选择器仍选 A）
            Packet("f", 2, 10),  # 想换 B，不安全，挂起
        ]
        # 水位只到 0，而 A 上已安排到 seq 1 => 未排空。
        receipts = [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=6)]
        result = scheduler.simulate(packets, receipts)

        self.assertEqual(len(result.scheduled), 2)
        self.assertEqual(len(result.blocked), 1)
        self.assertEqual(result.blocked[0].seq, 2)

    def test_receipt_for_other_flow_does_not_release(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_then("B-fast"),
        )
        packets = [Packet("f", 0, 0), Packet("f", 1, 5)]
        receipts = [DrainReceipt("g", "A-slow", watermark_seq=0, drain_tick=8)]
        result = scheduler.simulate(packets, receipts)

        self.assertEqual(len(result.scheduled), 1)
        self.assertEqual(len(result.blocked), 1)


class SameTickBurstTest(unittest.TestCase):
    """同拍相邻包不能被换链拆开。"""

    def setUp(self) -> None:
        self.links = [
            LinkSpec("A", capacity_per_tick=1, min_delay=5, max_delay=9),
            LinkSpec("B", capacity_per_tick=1, min_delay=1, max_delay=2),
        ]

    def test_same_tick_burst_stays_together(self):
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=0, selector=first_then("B")
        )
        packets = [
            Packet("f", 0, 0),
            Packet("f", 1, 0),  # 同拍，禁止换 B；A 容量 1 => 排队到 tick 1
        ]
        result = scheduler.simulate(packets)

        p0, p1 = result.flow_packets("f")
        self.assertEqual(p0.link_id, "A")
        self.assertEqual(p1.link_id, "A")
        self.assertEqual(p0.departure_tick, 0)
        self.assertEqual(p1.departure_tick, 1)
        self.assertEqual(p1.decision, DECISION_STAY)
        self.assertEqual((p1.earliest_arrival, p1.latest_arrival), (6, 10))


class CapacityTest(unittest.TestCase):
    """容量按已经安排的发送计算，跨流共享。"""

    def test_queueing_delays_departure_and_can_make_switch_safe(self):
        links = [
            LinkSpec("A", capacity_per_tick=1, min_delay=5, max_delay=9),
            LinkSpec("B", capacity_per_tick=1, min_delay=1, max_delay=2),
        ]

        def selector(ctx: SelectorContext) -> str:
            if ctx.flow_id == "x":
                return "B"
            if ctx.current_link is None:
                return "A"
            return "B"  # f 的后续包尝试换到 B

        scheduler = ForwardingScheduler(
            links, idle_threshold=3, selector=selector
        )
        packets = [
            Packet("f", 0, 0),   # A tick0，区间 [5,9]
            Packet("x", 0, 5),   # 占 B tick5
            Packet("f", 1, 5),   # 空闲 5 > 3；B tick5 被占 => 本应 tick6 出发
        ]
        result = scheduler.simulate(packets)

        x0 = result.packet("x", 0)
        f0 = result.packet("f", 0)
        f1 = result.packet("f", 1)
        self.assertEqual((x0.link_id, x0.departure_tick), ("B", 5))
        self.assertEqual((f0.link_id, f0.departure_tick), ("A", 0))
        # B 排队后最早到达 = 6 + 1 = 7 < 旧末包最晚到达 9 => 仍不安全，留 A。
        self.assertEqual(f1.link_id, "A")
        self.assertEqual(f1.decision, DECISION_STAY)
        self.assertEqual(f1.departure_tick, 5)

    def test_initial_queue_consumes_early_slots(self):
        links = [LinkSpec("A", capacity_per_tick=1, min_delay=1, max_delay=1,
                          initial_queue=2)]
        scheduler = ForwardingScheduler(links, idle_threshold=0)
        packets = [Packet("f", 0, 0)]
        result = scheduler.simulate(packets)
        # 初始排队 2 个、每拍 1 个：tick0、tick1 被占，新包 tick2 才能发。
        sp = result.packet("f", 0)
        self.assertEqual(sp.departure_tick, 2)
        self.assertEqual((sp.earliest_arrival, sp.latest_arrival), (3, 3))


class IdleThresholdTest(unittest.TestCase):
    def setUp(self) -> None:
        self.links = [
            LinkSpec("A", capacity_per_tick=2, min_delay=1, max_delay=1),
            LinkSpec("B", capacity_per_tick=2, min_delay=1, max_delay=1),
        ]

    def test_boundary_idle_values(self):
        # 阈值 3：空闲需严格大于 3 才允许换链。
        scheduler = ForwardingScheduler(
            self.links, idle_threshold=3, selector=first_then("B")
        )

        # 空闲恰好 3 => 不换。
        r1 = scheduler.simulate([Packet("f", 0, 0), Packet("f", 1, 3)])
        self.assertEqual(r1.packet("f", 1).link_id, "A")
        self.assertEqual(r1.packet("f", 1).decision, DECISION_STAY)

        # 空闲 4 => 允许评估换链；同延迟下不等式安全 => 换到 B。
        r2 = scheduler.simulate([Packet("g", 0, 0), Packet("g", 1, 4)])
        self.assertEqual(r2.packet("g", 1).link_id, "B")
        self.assertEqual(r2.packet("g", 1).decision, DECISION_SWITCH)

    def test_first_packet_uses_selector(self):
        scheduler = ForwardingScheduler(self.links, idle_threshold=0)
        result = scheduler.simulate([Packet("f", 0, 7)])
        sp = result.packet("f", 0)
        # 默认最空闲选择器：平局取 id 字典序最小者 A。
        self.assertEqual(sp.link_id, "A")
        self.assertEqual(sp.decision, DECISION_INITIAL)
        self.assertEqual(sp.departure_tick, 7)


class WaitPolicyHeldQueueTest(unittest.TestCase):
    def test_held_packets_keep_fifo_order_and_follow_after_release(self):
        links = [
            LinkSpec("A", capacity_per_tick=1, min_delay=8, max_delay=12),
            LinkSpec("B", capacity_per_tick=1, min_delay=1, max_delay=2),
        ]
        scheduler = ForwardingScheduler(
            links, idle_threshold=0,
            switch_policy=POLICY_WAIT, selector=first_then("B"),
        )
        packets = [
            Packet("f", 0, 0),   # A
            Packet("f", 1, 2),   # 想换 B 不安全 -> 挂起
            Packet("f", 2, 3),   # 同流已有挂起包 -> 排队，不可超越
        ]
        receipts = [DrainReceipt("f", "A", watermark_seq=0, drain_tick=9)]
        result = scheduler.simulate(packets, receipts)

        self.assertEqual(result.blocked, [])
        seq_packets = result.flow_packets("f")
        self.assertEqual([sp.seq for sp in seq_packets], [0, 1, 2])
        self.assertEqual(seq_packets[0].link_id, "A")
        self.assertEqual(seq_packets[1].link_id, "B")
        self.assertEqual(seq_packets[2].link_id, "B")
        self.assertEqual(seq_packets[1].decision, DECISION_AFTER_RECEIPT)
        self.assertEqual(seq_packets[2].decision, DECISION_AFTER_RECEIPT)
        # B 每拍 1 个：seq1 出发 tick9，seq2 顺延 tick10。
        self.assertEqual(seq_packets[1].departure_tick, 9)
        self.assertEqual(seq_packets[2].departure_tick, 10)
        self.assertEqual(
            (seq_packets[1].earliest_arrival, seq_packets[1].latest_arrival),
            (10, 11),
        )

    def test_receipt_before_packet_allows_switch(self):
        links = [
            LinkSpec("A", capacity_per_tick=2, min_delay=8, max_delay=12),
            LinkSpec("B", capacity_per_tick=2, min_delay=1, max_delay=2),
        ]
        scheduler = ForwardingScheduler(
            links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_then("B"),
        )
        packets = [Packet("f", 0, 0), Packet("f", 1, 5)]
        # 回执 tick8 才到（晚于发包 tick5）：包先挂起，回执后改走 B。
        receipts = [DrainReceipt("f", "A", watermark_seq=0, drain_tick=8)]
        result = scheduler.simulate(packets, receipts)

        p1 = result.packet("f", 1)
        self.assertEqual(result.blocked, [])
        self.assertEqual(p1.link_id, "B")
        self.assertEqual(p1.departure_tick, 8)

    def test_receipt_at_same_tick_as_packet_is_observable(self):
        links = [
            LinkSpec("A", capacity_per_tick=2, min_delay=8, max_delay=12),
            LinkSpec("B", capacity_per_tick=2, min_delay=1, max_delay=2),
        ]
        scheduler = ForwardingScheduler(
            links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_then("B"),
        )
        packets = [Packet("f", 0, 0), Packet("f", 1, 5)]
        # 回执与发包同拍（tick5）：事件循环先处理回执，包无需挂起即换 B。
        receipts = [DrainReceipt("f", "A", watermark_seq=0, drain_tick=5)]
        result = scheduler.simulate(packets, receipts)

        p1 = result.packet("f", 1)
        self.assertEqual(result.blocked, [])
        self.assertEqual(p1.link_id, "B")
        self.assertEqual(p1.decision, DECISION_AFTER_RECEIPT)
        self.assertEqual(p1.departure_tick, 5)


class ValidationTest(unittest.TestCase):
    def test_bad_constructor_arguments(self):
        good = LinkSpec("A", 1, 1, 2)
        with self.assertRaises(ValueError):
            ForwardingScheduler([], idle_threshold=1)
        with self.assertRaises(ValueError):
            ForwardingScheduler([good, good], idle_threshold=1)
        with self.assertRaises(ValueError):
            ForwardingScheduler([good], idle_threshold=-1)
        with self.assertRaises(ValueError):
            ForwardingScheduler([good], idle_threshold=1, switch_policy="nope")

    def test_bad_link_and_packet_fields(self):
        with self.assertRaises(ValueError):
            LinkSpec("", 1, 1, 2)
        with self.assertRaises(ValueError):
            LinkSpec("A", 0, 1, 2)
        with self.assertRaises(ValueError):
            LinkSpec("A", 1, 5, 2)
        with self.assertRaises(ValueError):
            Packet("", 0, 0)
        with self.assertRaises(ValueError):
            Packet("f", -1, 0)
        with self.assertRaises(ValueError):
            DrainReceipt("f", "A", 0, -1)

    def test_duplicate_packets_and_unknown_receipt_link(self):
        links = [LinkSpec("A", 1, 1, 2)]
        scheduler = ForwardingScheduler(links, idle_threshold=1)
        with self.assertRaises(ValueError):
            scheduler.simulate([Packet("f", 0, 0), Packet("f", 0, 1)])
        with self.assertRaises(ValueError):
            scheduler.simulate(
                [Packet("f", 0, 0)],
                [DrainReceipt("f", "ZZZ", 0, 1)],
            )

    def test_empty_input_returns_empty_result(self):
        scheduler = ForwardingScheduler(
            [LinkSpec("A", 1, 1, 2)], idle_threshold=1
        )
        result = scheduler.simulate([])
        self.assertEqual(result.scheduled, [])
        self.assertEqual(result.blocked, [])
        # 只给回执、没有包也是合法空转。
        result2 = scheduler.simulate(
            [], [DrainReceipt("f", "A", 0, 1)]
        )
        self.assertEqual(result2.scheduled, [])

    def test_selector_returning_unknown_link_is_rejected(self):
        links = [LinkSpec("A", 1, 1, 2)]
        scheduler = ForwardingScheduler(
            links, idle_threshold=0, selector=lambda ctx: "ZZZ"
        )
        with self.assertRaises(KeyError):
            scheduler.simulate([Packet("f", 0, 0)])

    def test_zero_delay_link_windows_are_single_tick(self):
        links = [LinkSpec("A", capacity_per_tick=1, min_delay=0, max_delay=0)]
        scheduler = ForwardingScheduler(links, idle_threshold=0)
        result = scheduler.simulate(
            [Packet("f", 0, 3), Packet("f", 1, 3)]
        )
        p0, p1 = result.flow_packets("f")
        # 零延迟：出发即到达；同拍两包受容量限制顺延一拍。
        self.assertEqual(
            (p0.departure_tick, p0.earliest_arrival, p0.latest_arrival),
            (3, 3, 3),
        )
        self.assertEqual(
            (p1.departure_tick, p1.earliest_arrival, p1.latest_arrival),
            (4, 4, 4),
        )


if __name__ == "__main__":
    unittest.main()
