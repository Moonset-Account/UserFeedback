"""手算场景：时刻换算、前导合并、保护间隔、授权链路与 deadline 边界。"""

import unittest

from onu_scheduler import (
    Burst,
    Frame,
    FrameWindow,
    Gear,
    Schedule,
    Scenario,
    Terminal,
    plan,
    replay,
    render_schedule,
)


def make_terminal(tid, owd=2, processing=1, rates=(10,), guard=None):
    gears = tuple(Gear(f"g{rate}", rate) for rate in rates)
    return Terminal(tid, owd, processing, gears, dict(guard or {}))


class SingleFrameTests(unittest.TestCase):
    def test_single_frame_center_timing(self):
        # owd=2 -> rtt=4, processing=1, preamble=3 => 首突发中心开始 = 4+1+3=8
        terminal = make_terminal("A", owd=2, processing=1, rates=(10,))
        scenario = Scenario((terminal,), (Frame("f1", "A", 25, 100),), preamble=3)
        schedule = plan(scenario)
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)

        burst = schedule.center_timetable[0]
        # 25 字节 / 10 字节每时隙 -> ceil = 3 时隙
        # 突发窗口含前导：中心 [5, 11)，帧窗口在前导之后 [8, 11)
        self.assertEqual(burst.center_start, 5)
        self.assertEqual(burst.center_end, 11)
        self.assertEqual(burst.local_start, 5 - 2)   # 3
        self.assertEqual(burst.local_end, 11 - 2)    # 9
        self.assertEqual(burst.grant_send_time, 5 - 4 - 1)  # 0
        self.assertEqual(schedule.frame_center_windows["f1"].start, 5 + 3)  # 前导之后
        self.assertEqual(schedule.on_time_bytes, 25)
        self.assertEqual(schedule.tail_time, 11)

    def test_deadline_equality_is_on_time(self):
        # 右端点恰好等于 deadline 属于如期。
        terminal = make_terminal("A", owd=1, processing=0, rates=(5,))
        # preamble=2 -> 开始 1*2+0+2=4, 10 字节 / 5 = 2 时隙 -> 右端点 6
        scenario = Scenario((terminal,), (Frame("f1", "A", 10, 6),), preamble=2)
        schedule = plan(scenario)
        self.assertEqual(schedule.selected_frame_ids, ("f1",))
        self.assertTrue(replay(scenario, schedule).ok)

    def test_frame_missing_deadline_is_dropped(self):
        terminal = make_terminal("A", owd=1, processing=0, rates=(5,))
        scenario = Scenario((terminal,), (Frame("f1", "A", 10, 5),), preamble=2)
        # 最早右端点为 6 > deadline 5，无法如期。
        schedule = plan(scenario)
        self.assertEqual(schedule.selected_frame_ids, ())
        self.assertEqual(schedule.tail_time, 0)
        self.assertEqual(schedule.on_time_bytes, 0)
        self.assertTrue(replay(scenario, schedule).ok)

    def test_period_boundary_enforced(self):
        terminal = make_terminal("A", owd=1, processing=0, rates=(5,))
        frame = Frame("f1", "A", 10, 100)
        scenario = Scenario((terminal,), (frame,), preamble=2, period=5)
        schedule = plan(scenario)
        self.assertEqual(schedule.selected_frame_ids, ())
        self.assertTrue(replay(scenario, schedule).ok)

        scenario_ok = Scenario((terminal,), (frame,), preamble=2, period=6)
        schedule_ok = plan(scenario_ok)
        self.assertEqual(schedule_ok.selected_frame_ids, ("f1",))
        self.assertTrue(replay(scenario_ok, schedule_ok).ok)


class PreambleTests(unittest.TestCase):
    def test_same_terminal_same_gear_one_preamble(self):
        terminal = make_terminal("A", owd=2, processing=1, rates=(10,))
        frames = (Frame("f1", "A", 10, 100), Frame("f2", "A", 10, 100))
        scenario = Scenario((terminal,), frames, preamble=3)
        schedule = plan(scenario)
        self.assertTrue(replay(scenario, schedule).ok)
        self.assertEqual(len(schedule.center_timetable), 1)
        burst = schedule.center_timetable[0]
        # 突发窗口 [5,10)：5=8-前导3，两个 1 时隙帧在前导之后背靠背
        self.assertEqual(burst.center_start, 5)
        self.assertEqual(burst.center_end, 10)
        self.assertEqual([w.frame_id for w in burst.frames], ["f1", "f2"])
        # 两帧背靠背
        self.assertEqual(burst.frames[0].end, burst.frames[1].start)

    def test_gear_switch_opens_new_burst_with_guard_and_preamble(self):
        # 同一终端切档的完整机制：手工构造两突发时间表，由回放独立校验
        # 保护间隔、前导、授权链路与本地坐标。
        guard = {("g10", "g20"): 4, ("g20", "g10"): 2}
        terminal = Terminal(
            "A", 2, 1, (Gear("g10", 10), Gear("g20", 20)), guard
        )
        frames = (Frame("f1", "A", 10, 100), Frame("f2", "A", 20, 100))
        scenario = Scenario((terminal,), frames, preamble=3)
        from onu_scheduler import Burst, FrameWindow, Schedule

        # 突发0 [5,9)：前导[5,8) + f1[8,9)；保护4 + 前导3
        # => 突发1 [13,17)：前导[13,16) + f2[16,17)
        b0 = Burst(
            burst_index=0, terminal_id="A", gear_id="g10",
            center_start=5, center_end=9, preamble_slots=3,
            local_start=3, local_end=7, grant_send_time=0,
            frames=(FrameWindow("f1", 8, 9),),
        )
        b1 = Burst(
            burst_index=1, terminal_id="A", gear_id="g20",
            center_start=13, center_end=17, preamble_slots=3,
            local_start=11, local_end=15, grant_send_time=8,
            frames=(FrameWindow("f2", 16, 17),),
        )
        schedule = Schedule(
            center_timetable=(b0, b1),
            terminal_timetables={"A": (b0, b1)},
            frame_center_windows={
                "f1": FrameWindow("f1", 8, 9),
                "f2": FrameWindow("f2", 16, 17),
            },
            frame_local_windows={
                "f1": FrameWindow("f1", 6, 7),
                "f2": FrameWindow("f2", 14, 15),
            },
            selected_frame_ids=("f1", "f2"),
            on_time_bytes=30,
            tail_time=17,
        )
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)

        # 保护间隔不足时回放必须报错：把突发1 起点前移 1 个时隙。
        from dataclasses import replace
        bad_b1 = replace(b1, center_start=12, local_start=10, grant_send_time=7)
        bad_schedule = replace(schedule, center_timetable=(b0, bad_b1),
                               terminal_timetables={"A": (b0, bad_b1)})
        bad_report = replay(scenario, bad_schedule)
        self.assertFalse(bad_report.ok)
        self.assertTrue(any("保护" in msg for msg in bad_report.violations))

    def test_guard_matrix_default_zero(self):
        # 未配置的 guard 键按 0 处理，只保留前导开销（手工构造回放）。
        terminal = Terminal("B", 1, 0, (Gear("lo", 1), Gear("hi", 100)), {})
        frames = (Frame("f1", "B", 5, 100), Frame("f2", "B", 5, 100))
        scenario = Scenario((terminal,), frames, preamble=2)
        from onu_scheduler import Burst, FrameWindow, Schedule

        # 突发0 [2,9)：前导[2,4)+f1[4,9)；guard0+前导2 => 突发1 [9,12)
        b0 = Burst(
            burst_index=0, terminal_id="B", gear_id="lo",
            center_start=2, center_end=9, preamble_slots=2,
            local_start=1, local_end=8, grant_send_time=0,
            frames=(FrameWindow("f1", 4, 9),),
        )
        b1 = Burst(
            burst_index=1, terminal_id="B", gear_id="hi",
            center_start=9, center_end=12, preamble_slots=2,
            local_start=8, local_end=11, grant_send_time=7,
            frames=(FrameWindow("f2", 11, 12),),
        )
        schedule = Schedule(
            center_timetable=(b0, b1),
            terminal_timetables={"B": (b0, b1)},
            frame_center_windows={
                "f1": FrameWindow("f1", 4, 9),
                "f2": FrameWindow("f2", 11, 12),
            },
            frame_local_windows={
                "f1": FrameWindow("f1", 3, 8),
                "f2": FrameWindow("f2", 10, 11),
            },
            selected_frame_ids=("f1", "f2"),
            on_time_bytes=10,
            tail_time=12,
        )
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)

    def test_cross_terminal_guard_applied_by_dp(self):
        # guard 由“新突发所属终端”的矩阵给出：A 的矩阵要求从 B 的档位
        # 切到 A 档位时留 6 时隙保护。
        a = Terminal(
            "A", 1, 0, (Gear("a10", 10),), {("b10", "a10"): 6}
        )
        b = Terminal("B", 1, 0, (Gear("b10", 10),), {})
        frames = (
            Frame("a1", "A", 10, 100),
            Frame("b1", "B", 10, 100),
        )
        scenario = Scenario((a, b), frames, preamble=2)
        schedule = plan(scenario)
        self.assertTrue(replay(scenario, schedule).ok)
        # 若 B 排前，A 受 6 时隙保护所限 tail=14；DP 选择 A 排前，
        # B 的矩阵无对应 guard（按 0），tail=8。
        order = schedule.frame_ids_in_center_order()
        self.assertEqual(order, ("a1", "b1"))
        ba, bb = schedule.center_timetable
        self.assertEqual(ba.terminal_id, "A")
        self.assertEqual(bb.terminal_id, "B")
        self.assertEqual((ba.center_start, ba.center_end), (2, 5))
        # B 帧最早 [4,5)，前导2 => B 突发起点 max(5, 2)=5，窗口 [5,8)
        self.assertEqual((bb.center_start, bb.center_end), (5, 8))
        self.assertEqual(schedule.tail_time, 8)

        # 反向顺序下 guard 必须生效：手工构造 B 在前、A 在后的时间表。
        b_first = (
            Burst(
                burst_index=0, terminal_id="B", gear_id="b10",
                center_start=2, center_end=5, preamble_slots=2,
                local_start=1, local_end=4, grant_send_time=0,
                frames=(FrameWindow("b1", 4, 5),),
            ),
            Burst(
                burst_index=1, terminal_id="A", gear_id="a10",
                center_start=11, center_end=14, preamble_slots=2,
                local_start=10, local_end=13, grant_send_time=9,
                frames=(FrameWindow("a1", 13, 14),),
            ),
        )
        guarded = Schedule(
            center_timetable=b_first,
            terminal_timetables={"A": (b_first[1],), "B": (b_first[0],)},
            frame_center_windows={
                "b1": FrameWindow("b1", 4, 5),
                "a1": FrameWindow("a1", 13, 14),
            },
            frame_local_windows={
                "b1": FrameWindow("b1", 3, 4),
                "a1": FrameWindow("a1", 12, 13),
            },
            selected_frame_ids=("b1", "a1"),
            on_time_bytes=20,
            tail_time=14,
        )
        self.assertTrue(replay(scenario, guarded).ok, replay(scenario, guarded).violations)


class TwoTerminalTests(unittest.TestCase):
    def test_interleaved_terminals_timeline_and_grant(self):
        a = make_terminal("A", owd=3, processing=2, rates=(10,))
        b = make_terminal("B", owd=1, processing=1, rates=(10,))
        frames = (
            Frame("a1", "A", 10, 100),
            Frame("b1", "B", 10, 100),
            Frame("a2", "A", 10, 100),
        )
        scenario = Scenario((a, b), frames, preamble=2,
                            period=None)
        schedule = plan(scenario)
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)

        # A: rtt6+proc2+pre2 = 10 开始；B: rtt2+proc1+pre2 = 5 开始。
        # 最优把 B 排前面可获得更小 tail：B[5,6), 然后 A 突发。
        order = schedule.frame_ids_in_center_order()
        self.assertEqual(order[0], "b1")
        self.assertEqual(set(order), {"a1", "a2", "b1"})

        # A 的两个帧应被合并进同一个突发（中间隔着 B，但重排后 A 帧相邻）。
        a_bursts = schedule.terminal_timetables["A"]
        self.assertEqual(len(a_bursts), 1)
        self.assertEqual([w.frame_id for w in a_bursts[0].frames], ["a1", "a2"])

        # 授权链路：grant + owd + processing <= 本地发射开始（构造取等号）。
        for burst in schedule.center_timetable:
            t = a if burst.terminal_id == "A" else b
            self.assertEqual(
                burst.grant_send_time + t.one_way_delay + t.processing_time,
                burst.local_start,
            )

        # 本地窗口 = 中心窗口平移一个单程时延。
        for fid in ("a1", "a2", "b1"):
            term = a if fid.startswith("a") else b
            cw = schedule.frame_center_windows[fid]
            lw = schedule.frame_local_windows[fid]
            self.assertEqual(lw.start, cw.start - term.one_way_delay)
            self.assertEqual(lw.end, cw.end - term.one_way_delay)

    def test_render_contains_both_timetables(self):
        a = make_terminal("A", owd=3, processing=2)
        scenario = Scenario((a,), (Frame("f1", "A", 10, 100),), preamble=2)
        schedule = plan(scenario)
        text = render_schedule(scenario, schedule)
        self.assertIn("中心接收时间表", text)
        self.assertIn("本地发射时间表", text)
        self.assertIn("f1", text)


class ValidationTests(unittest.TestCase):
    def test_rtt_is_twice_one_way(self):
        terminal = make_terminal("A", owd=7)
        self.assertEqual(terminal.rtt, 14)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            Gear("g", 0)
        with self.assertRaises(ValueError):
            Terminal("A", -1, 0, (Gear("g", 1),), {})
        with self.assertRaises(ValueError):
            Terminal("A", 1, -1, (Gear("g", 1),), {})
        with self.assertRaises(ValueError):
            Terminal("A", 1, 0, (), {})
        with self.assertRaises(ValueError):
            Terminal("A", 1, 0, (Gear("g", 1),), {("g", "g"): -1})
        with self.assertRaises(ValueError):
            Terminal("A", 1, 0, (Gear("g", 1),), {("g",): 1})
        good = Terminal("A", 1, 0, (Gear("g", 1),), {})
        with self.assertRaises(ValueError):
            Scenario((good,), (Frame("f1", "Z", 1, 10),), preamble=1)
        with self.assertRaises(ValueError):
            Scenario((good,), (Frame("f1", "A", 0, 10),), preamble=1)
        with self.assertRaises(ValueError):
            Scenario((good,), (Frame("f1", "A", 1, -1),), preamble=1)
        with self.assertRaises(ValueError):
            Scenario((good,), (Frame("f1", "A", 1, 1),), preamble=-1)

    def test_more_than_twelve_frames_rejected(self):
        terminal = make_terminal("A")
        frames = tuple(Frame(f"f{i}", "A", 1, 1000) for i in range(13))
        with self.assertRaises(ValueError):
            Scenario((terminal,), frames, preamble=1)


if __name__ == "__main__":
    unittest.main()
