"""Replayer 端到端离线单元测试。

所有数据均为本地合成的整数时间单位场景，覆盖：
非抢占、严格优先级与同优先级 FIFO、队首阻塞（其他开放优先级仍参选）、
同刻先结算传完/到达再仲裁、跨周期拼接窗口、窗口太短、门永不开放、
多跳传播延迟、期限判定与阻塞取证。
"""

import unittest

from gatesim import (
    BlockReason,
    FrameSpec,
    HopSpec,
    simulate,
)


class ArbitrationTest(unittest.TestCase):
    def test_non_preemption_and_link_busy_evidence(self):
        hop = HopSpec(
            hop_id="H",
            period=100,
            phase=0,
            # 两个优先级均整周期常开
            open_intervals={1: [(0, 100)], 2: [(0, 100)]},
            transmit_time=10,
            propagation_delay=0,
        )
        frames = [
            FrameSpec("low", priority=1, arrival=0),
            FrameSpec("high", priority=2, arrival=5),
        ]
        rep = simulate([hop], frames)

        # 低优先级 0 开传，高优先级 5 到达时不能抢占
        self.assertEqual(rep.start_time("low", "H"), 0)
        self.assertEqual(rep.end_time("low", "H"), 10)
        self.assertEqual(rep.start_time("high", "H"), 10)
        self.assertEqual(rep.end_time("high", "H"), 20)
        self.assertEqual(rep.delivery_time("high"), 20)

        blockers = rep.blockers("high")
        self.assertEqual(len(blockers), 1)
        obs = blockers[0]
        self.assertEqual(obs.time, 5)
        self.assertEqual(obs.reason, BlockReason.LINK_BUSY)
        self.assertEqual(obs.blocking_frame_id, "low")

        # 帧已开传后 blocker_at 返回 None
        self.assertIsNotNone(rep.blocker_at("high", 5))
        self.assertIsNone(rep.blocker_at("high", 10))
        self.assertIsNone(rep.blocker_at("high", 0))  # 尚未到达

    def test_head_of_line_blocking_other_open_priority_still_runs(self):
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            open_intervals={
                3: [(8, 10)],   # 高优先级每周期只在 [8,10) 开放
                1: [(0, 10)],   # 低优先级常开
            },
            transmit_time=2,
        )
        frames = [
            FrameSpec("HOL", priority=3, arrival=0),
            FrameSpec("low", priority=1, arrival=0),
        ]
        rep = simulate([hop], frames)

        # 高优先级队首被关闭的门挡住，低优先级仍在 0 开传
        self.assertEqual(rep.start_time("low", "H"), 0)
        self.assertEqual(rep.end_time("low", "H"), 2)
        self.assertEqual(rep.start_time("HOL", "H"), 8)
        self.assertEqual(rep.end_time("HOL", "H"), 10)
        self.assertEqual(rep.delivery_time("HOL"), 10)

        hol = rep.blockers("HOL")
        self.assertEqual(hol[0].time, 0)
        self.assertEqual(hol[0].reason, BlockReason.GATE_CLOSED)
        self.assertEqual(hol[0].gate_window, (0, 8))
        # 门开后直接开传，不再有阻塞记录
        self.assertEqual(len(hol), 1)

        # 低优先级在 0 赢得链路，没有任何阻塞记录
        self.assertEqual(rep.blockers("low"), [])

    def test_priority_wait_and_strict_priority_order(self):
        hop = HopSpec(
            hop_id="H",
            period=100,
            phase=0,
            open_intervals={1: [(0, 100)], 2: [(0, 100)], 3: [(0, 100)]},
            transmit_time=4,
        )
        frames = [
            FrameSpec("a", priority=1, arrival=0),
            FrameSpec("b", priority=2, arrival=0),
            FrameSpec("c", priority=3, arrival=0),
        ]
        rep = simulate([hop], frames)
        self.assertEqual(rep.start_time("c", "H"), 0)
        self.assertEqual(rep.start_time("b", "H"), 4)
        self.assertEqual(rep.start_time("a", "H"), 8)

        for fid, winner in (("b", "c"), ("a", "b")):
            obs = rep.blockers(fid)
            self.assertEqual(len(obs), 1)
            self.assertEqual(obs[0].reason, BlockReason.PRIORITY_WAIT)
            self.assertEqual(obs[0].blocking_frame_id, winner)

    def test_same_priority_is_fifo(self):
        hop = HopSpec(
            hop_id="H",
            period=100,
            phase=0,
            open_intervals={2: [(0, 100)]},
            transmit_time=3,
        )
        frames = [
            FrameSpec("f1", priority=2, arrival=0),
            FrameSpec("f2", priority=2, arrival=0),
            FrameSpec("f3", priority=2, arrival=0),
        ]
        rep = simulate([hop], frames)
        self.assertEqual(rep.start_time("f1", "H"), 0)
        self.assertEqual(rep.start_time("f2", "H"), 3)
        self.assertEqual(rep.start_time("f3", "H"), 6)

        obs2 = rep.blockers("f2")
        self.assertEqual(len(obs2), 1)
        self.assertEqual(obs2[0].reason, BlockReason.QUEUE_AHEAD)
        self.assertEqual(obs2[0].blocking_frame_id, "f1")

        obs3 = rep.blockers("f3")
        reasons = {(o.reason, o.blocking_frame_id) for o in obs3}
        self.assertIn((BlockReason.QUEUE_AHEAD, "f1"), reasons)
        self.assertIn((BlockReason.QUEUE_AHEAD, "f2"), reasons)

    def test_simultaneous_end_and_arrival_settle_before_arbitration(self):
        hop = HopSpec(
            hop_id="H",
            period=100,
            phase=0,
            open_intervals={1: [(0, 100)], 2: [(0, 100)]},
            transmit_time=5,
        )
        frames = [
            FrameSpec("incumbent", priority=1, arrival=0),
            # 与 incumbent 发完同一刻到达的高优先级帧
            FrameSpec("arriver", priority=2, arrival=5),
        ]
        rep = simulate([hop], frames)
        # 先结算传完再仲裁，arriver 恰在 5 开传
        self.assertEqual(rep.start_time("arriver", "H"), 5)
        self.assertEqual(rep.end_time("arriver", "H"), 10)
        self.assertEqual(rep.blockers("arriver"), [])

        # 事件时间轴上同刻 transmission_end 先于 arrival
        kinds = [
            (e.time, e.kind)
            for e in rep.frame_events("arriver")
        ]
        self.assertEqual(kinds[0], (5, "arrival"))
        global_kinds = [(e.time, e.kind) for e in rep.events()]
        end_pos = global_kinds.index((5, "transmission_end"))
        arr_pos = global_kinds.index((5, "arrival"))
        self.assertLess(end_pos, arr_pos)

    def test_multi_hop_propagation_and_deadline(self):
        h1 = HopSpec(
            "H1",
            period=100,
            phase=0,
            open_intervals={2: [(0, 100)]},
            transmit_time=10,
            propagation_delay=3,
        )
        h2 = HopSpec(
            "H2",
            period=100,
            phase=0,
            open_intervals={2: [(0, 100)]},
            transmit_time=10,
            propagation_delay=4,
        )
        frames = [
            FrameSpec("on_time", priority=2, arrival=0, deadline=55),
            FrameSpec("late", priority=2, arrival=0, deadline=40),
            FrameSpec("no_deadline", priority=2, arrival=0),
        ]
        rep = simulate([h1, h2], frames)

        # 三帧在同优先级 FIFO 下逐跳串行：
        # H1: 0-10 / 10-20 / 20-30，发完各加 3 传播到 H2
        expected = {
            "on_time": ((0, 10, 13), (13, 23, 27)),
            "late": ((10, 20, 23), (23, 33, 37)),
            "no_deadline": ((20, 30, 33), (33, 43, 47)),
        }
        for fid, (l1, l2) in expected.items():
            leg1 = rep.leg(fid, "H1")
            self.assertEqual(
                (leg1.start_time, leg1.end_time, leg1.departure_time), l1
            )
            self.assertEqual(leg1.arrival_time, 0)
            leg2 = rep.leg(fid, "H2")
            self.assertEqual(leg2.arrival_time, l1[2])
            self.assertEqual(
                (leg2.start_time, leg2.end_time, leg2.departure_time), l2
            )
            self.assertEqual(rep.delivery_time(fid), l2[2])
            self.assertEqual(rep.trace(fid).status, "delivered")

        self.assertTrue(rep.on_time("on_time"))
        self.assertFalse(rep.on_time("late"))
        self.assertIsNone(rep.on_time("no_deadline"))

        # late 在 H1 被同优先级队首 on_time 挡住
        late_h1 = [
            o
            for o in rep.blockers("late")
            if o.hop_id == "H1" and o.reason is BlockReason.QUEUE_AHEAD
        ]
        self.assertTrue(late_h1)
        self.assertEqual(late_h1[0].blocking_frame_id, "on_time")
        # no_deadline 在两跳都有等待证据
        self.assertEqual(
            {o.hop_id for o in rep.blockers("no_deadline")}, {"H1", "H2"}
        )

    def test_cross_cycle_spliced_window_carries_the_frame(self):
        # 周期 10：[0,2) 与 [8,10) 跨周期拼接，
        # 形成两个连续窗口 [-2,3) 与 [8,12)
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            open_intervals={2: [(0, 2), (8, 10)]},
            transmit_time=4,
        )
        frames = [
            FrameSpec("early", priority=2, arrival=-2),
            FrameSpec("later", priority=2, arrival=5),
        ]
        rep = simulate([hop], frames)

        # early 恰在拼接窗口 [-2,3) 起点到达并开传，2 发完（跨周期边界）
        self.assertEqual(rep.start_time("early", "H"), -2)
        self.assertEqual(rep.end_time("early", "H"), 2)

        # later 到达时门关闭 [5,8)，8 进入拼接窗口 [8,12) 后开传
        self.assertEqual(rep.start_time("later", "H"), 8)
        self.assertEqual(rep.end_time("later", "H"), 12)

        obs = rep.blockers("later")
        self.assertEqual(len(obs), 1)
        self.assertEqual(obs[0].reason, BlockReason.GATE_CLOSED)
        self.assertEqual(obs[0].gate_window, (5, 8))

        # 门控表直接核对：9 所在窗口正是跨周期拼接窗口 [8,12)
        self.assertEqual(
            rep.gate_schedule("H", 2).window_containing(9), (8, 12)
        )

    def test_window_too_short_waits_for_next_window(self):
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            # 每周期 [0,3) 开放，传输需 4：永远差 1
            open_intervals={2: [(0, 3)]},
            transmit_time=4,
        )
        frame = FrameSpec("f", priority=2, arrival=0)
        # 视界 25：在 0、10、20 三个窗口起点各观测一次“窗口太短”，
        # 下一次唤醒（30）不早于视界，仿真结束并判定未送达。
        rep = simulate([hop], [frame], horizon=25)

        self.assertIsNone(rep.start_time("f", "H"))
        self.assertIsNone(rep.delivery_time("f"))
        self.assertEqual(rep.trace("f").status, "undelivered")

        obs = rep.blockers("f")
        self.assertTrue(obs)
        self.assertTrue(
            all(o.reason is BlockReason.WINDOW_TOO_SHORT for o in obs)
        )
        self.assertEqual(obs[0].gate_window, (0, 3))
        # 每个周期窗口起点都留一条证据
        self.assertEqual([o.time for o in obs], [0, 10, 20])

    def test_never_open_priority_drains_as_undelivered(self):
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            open_intervals={2: [(0, 10)]},  # 只有优先级 2 有门
            transmit_time=2,
        )
        frames = [
            FrameSpec("runnable", priority=2, arrival=0),
            FrameSpec("starved", priority=1, arrival=0),
        ]
        rep = simulate([hop], frames)
        self.assertEqual(rep.delivery_time("runnable"), 2)
        self.assertIsNone(rep.delivery_time("starved"))

        obs = rep.blockers("starved")
        self.assertEqual(len(obs), 1)
        self.assertEqual(obs[0].reason, BlockReason.GATE_CLOSED)
        self.assertEqual(obs[0].gate_window, (0, None))  # 永不开放

    def test_convergence_cap_raises_on_unschedulable_frame(self):
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            open_intervals={2: [(0, 3)]},
            transmit_time=4,
        )
        with self.assertRaises(RuntimeError):
            simulate([hop], [FrameSpec("f", priority=2, arrival=0)], max_events=50)

    def test_duplicate_wake_events_are_coalesced(self):
        # 与队首阻塞场景同构：两个被不同门挡住的队首可能请求同一唤醒时刻
        hop = HopSpec(
            hop_id="H",
            period=10,
            phase=0,
            open_intervals={
                3: [(8, 10)],
                2: [(8, 10)],
                1: [(0, 10)],
            },
            transmit_time=2,
        )
        frames = [
            FrameSpec("a", priority=3, arrival=0),
            FrameSpec("b", priority=2, arrival=0),
            FrameSpec("c", priority=1, arrival=0),
        ]
        rep = simulate([hop], frames)
        retries = [e for e in rep.events() if e.kind == "gate_retry"]
        # 两个关闭的门都请求在 8 唤醒，同跳只保留一个事件
        self.assertEqual(len(retries), 1)
        self.assertEqual(retries[0].time, 8)
        self.assertEqual(rep.start_time("a", "H"), 8)
        self.assertEqual(rep.start_time("b", "H"), 10)

    def test_validation_errors(self):
        good = HopSpec(
            "H", 10, 0, {1: [(0, 10)]}, transmit_time=1
        )
        with self.assertRaises(ValueError):
            simulate(
                [good, HopSpec("H", 10, 0, {1: [(0, 10)]}, transmit_time=1)],
                [FrameSpec("f", 1, 0)],
            )
        with self.assertRaises(ValueError):
            simulate(
                [HopSpec("H", 10, 0, {1: [(0, 10)]}, transmit_time=0)],
                [FrameSpec("f", 1, 0)],
            )
        with self.assertRaises(ValueError):
            simulate(
                [good],
                [FrameSpec("f", 1, 0, route=["NOPE"])],
            )
        with self.assertRaises(ValueError):
            simulate([good], [FrameSpec("f", 1, 0, route=[])])
        with self.assertRaises(KeyError):
            simulate([good], [FrameSpec("f", 1, 0)]).trace("missing")


if __name__ == "__main__":
    unittest.main()
