"""receive_windows / flow_trajectory / validate_schedule 的单元测试。"""

import unittest

from forwarding_sim import (
    DrainReceipt,
    ForwardingScheduler,
    LinkSpec,
    Packet,
    POLICY_WAIT,
    ScheduledPacket,
    flow_trajectory,
    receive_windows,
    validate_schedule,
)


def build_links():
    return [
        LinkSpec("A-slow", capacity_per_tick=2, min_delay=8, max_delay=12),
        LinkSpec("B-fast", capacity_per_tick=2, min_delay=1, max_delay=2),
    ]


def first_slow_then_fast(ctx):
    """首包走慢链路 A，之后的换链评估挑快链路 B。"""
    if ctx.current_link is None:
        return "A-slow"
    return "B-fast"


class ReplayTest(unittest.TestCase):
    def test_windows_match_hand_calculated_trajectory(self):
        links = build_links()
        link_map = {l.link_id: l for l in links}

        scheduler = ForwardingScheduler(
            links, idle_threshold=3, selector=first_slow_then_fast
        )
        packets = [
            Packet("f", 0, 0),   # A，区间 [8,12]
            Packet("f", 1, 5),   # 换 B 不安全（6 < 12）-> 留 A，区间 [13,17]
            Packet("f", 2, 12),  # 换 B：最早 13 < 旧末包最晚 17 -> 仍留 A
        ]
        result = scheduler.simulate(packets)
        self.assertEqual(result.blocked, [])

        windows = receive_windows(result.scheduled, link_map)
        self.assertEqual(
            [(w.flow_id, w.seq) for w in windows],
            [("f", 0), ("f", 1), ("f", 2)],
        )
        self.assertEqual(
            (windows[0].earliest_arrival, windows[0].latest_arrival), (8, 12)
        )
        self.assertEqual(
            (windows[1].earliest_arrival, windows[1].latest_arrival), (13, 17)
        )
        self.assertEqual(
            (windows[2].earliest_arrival, windows[2].latest_arrival), (20, 24)
        )

        trajectory = flow_trajectory(result.scheduled, link_map, "f")
        self.assertEqual([w.seq for w in trajectory], [0, 1, 2])
        self.assertEqual(
            [w.link_id for w in trajectory],
            ["A-slow", "A-slow", "A-slow"],
        )

    def test_windows_show_safe_switch_after_long_enough_gap(self):
        # 空闲足够久后新链路最早到达不早于旧末包最晚到达，才真正换链。
        links = build_links()
        link_map = {l.link_id: l for l in links}
        scheduler = ForwardingScheduler(
            links, idle_threshold=3, selector=first_slow_then_fast
        )
        packets = [
            Packet("f", 0, 0),   # A，[8,12]
            Packet("f", 1, 5),   # 留 A，[13,17]
            Packet("f", 2, 17),  # B 最早 18 >= 17 -> 安全换链，[18,19]
        ]
        result = scheduler.simulate(packets)
        trajectory = flow_trajectory(result.scheduled, link_map, "f")
        self.assertEqual(
            [w.link_id for w in trajectory],
            ["A-slow", "A-slow", "B-fast"],
        )
        self.assertEqual(
            (trajectory[2].earliest_arrival, trajectory[2].latest_arrival),
            (18, 19),
        )

    def test_wait_policy_replay_windows_after_receipt(self):
        links = build_links()
        link_map = {l.link_id: l for l in links}

        scheduler = ForwardingScheduler(
            links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_slow_then_fast,
        )
        result = scheduler.simulate(
            [Packet("f", 0, 0), Packet("f", 1, 5)],
            [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=8)],
        )
        windows = {w.seq: w for w in receive_windows(result.scheduled, link_map)}
        self.assertEqual(windows[0].link_id, "A-slow")
        self.assertEqual(
            (windows[0].earliest_arrival, windows[0].latest_arrival), (8, 12)
        )
        self.assertEqual(windows[1].link_id, "B-fast")
        self.assertEqual(windows[1].departure_tick, 8)
        self.assertEqual(
            (windows[1].earliest_arrival, windows[1].latest_arrival), (9, 10)
        )

    def test_validate_accepts_scheduler_output(self):
        links = build_links()
        link_map = {l.link_id: l for l in links}

        scheduler = ForwardingScheduler(
            links, idle_threshold=3,
            switch_policy=POLICY_WAIT, selector=first_slow_then_fast,
        )
        receipts = [DrainReceipt("f", "A-slow", watermark_seq=1, drain_tick=9)]
        result = scheduler.simulate(
            [
                Packet("f", 0, 0),
                Packet("f", 1, 0),   # 同拍突发
                Packet("f", 2, 5),   # 挂起
                Packet("g", 0, 2),
            ],
            receipts,
        )
        self.assertEqual(result.blocked, [])
        issues = validate_schedule(result.scheduled, link_map, receipts)
        self.assertEqual(issues, [])

    def test_validate_after_receipt_without_receipt_is_flagged(self):
        link_map = {l.link_id: l for l in build_links()}
        bad = [
            ScheduledPacket("f", 0, 0, "A-slow", 0, 8, 12, "initial"),
            ScheduledPacket("f", 1, 8, "B-fast", 8, 9, 10, "after_receipt"),
        ]
        # 不提供任何回执：after_receipt 换链无法自证，必须报违例。
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("排空回执" in msg for msg in issues), issues)

    def test_validate_after_receipt_with_insufficient_watermark_is_flagged(self):
        link_map = {l.link_id: l for l in build_links()}
        scheduled = [
            ScheduledPacket("f", 0, 0, "A-slow", 0, 8, 12, "initial"),
            ScheduledPacket("f", 1, 1, "A-slow", 1, 9, 13, "stay"),
            ScheduledPacket("f", 2, 8, "B-fast", 8, 9, 10, "after_receipt"),
        ]
        # 旧链路 A 上本流末包序号为 1，水位 0 不覆盖它。
        receipts = [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=7)]
        issues = validate_schedule(scheduled, link_map, receipts)
        self.assertTrue(
            any("未覆盖旧链路" in msg for msg in issues), issues
        )

    def test_validate_after_receipt_arriving_too_late_is_flagged(self):
        link_map = {l.link_id: l for l in build_links()}
        scheduled = [
            ScheduledPacket("f", 0, 0, "A-slow", 0, 8, 12, "initial"),
            ScheduledPacket("f", 1, 8, "B-fast", 8, 9, 10, "after_receipt"),
        ]
        # 回执 tick10 才到，晚于新链路首包出发拍 8。
        receipts = [DrainReceipt("f", "A-slow", watermark_seq=0, drain_tick=10)]
        issues = validate_schedule(scheduled, link_map, receipts)
        self.assertTrue(any("才到达" in msg for msg in issues), issues)

    def test_validate_detects_capacity_violation(self):
        link_map = {l.link_id: l for l in build_links()}
        # 手工构造：A-slow 每拍容量 2，却在 tick0 塞 3 个包。
        bad = [
            ScheduledPacket("f", i, 0, "A-slow", 0, 8, 12, "initial")
            for i in range(3)
        ]
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("容量" in msg for msg in issues), issues)

    def test_validate_detects_same_tick_split(self):
        link_map = {l.link_id: l for l in build_links()}
        bad = [
            ScheduledPacket("f", 0, 0, "A-slow", 0, 8, 12, "initial"),
            ScheduledPacket("f", 1, 0, "B-fast", 0, 1, 2, "switch"),
        ]
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("同拍" in msg for msg in issues), issues)

    def test_validate_detects_cross_link_reordering(self):
        link_map = {l.link_id: l for l in build_links()}
        bad = [
            ScheduledPacket("f", 0, 0, "A-slow", 0, 8, 12, "initial"),
            # 新链路首包最早到达 6 < 旧末包最晚到达 12。
            ScheduledPacket("f", 1, 5, "B-fast", 5, 6, 7, "switch"),
        ]
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("最早到达" in msg for msg in issues), issues)

    def test_validate_detects_departure_before_send(self):
        link_map = {l.link_id: l for l in build_links()}
        bad = [ScheduledPacket("f", 0, 5, "B-fast", 3, 4, 5, "initial")]
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("早于发包拍" in msg for msg in issues), issues)

    def test_validate_detects_unknown_link(self):
        link_map = {l.link_id: l for l in build_links()}
        bad = [ScheduledPacket("f", 0, 0, "ZZZ", 0, 0, 0, "initial")]
        issues = validate_schedule(bad, link_map)
        self.assertTrue(any("未知链路" in msg for msg in issues), issues)

    def test_initial_queue_capacity_violation_detected(self):
        links = [LinkSpec("A", capacity_per_tick=1, min_delay=1, max_delay=1,
                          initial_queue=1)]
        # tick0 唯一槽位被初始排队占用，再安排一个包即超限。
        bad = [ScheduledPacket("f", 0, 0, "A", 0, 1, 1, "initial")]
        issues = validate_schedule(bad, links)
        self.assertTrue(any("容量" in msg for msg in issues), issues)


if __name__ == "__main__":
    unittest.main()
