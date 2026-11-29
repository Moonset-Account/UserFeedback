"""额外边界与交错场景：零前导、零处理、字节丢弃、多终端交错与确定性。"""

import unittest

from onu_scheduler import (
    Frame,
    Gear,
    Scenario,
    Terminal,
    plan,
    replay,
)


def term(tid, owd, processing, rate, guard=None):
    return Terminal(
        tid, owd, processing, (Gear(f"{tid}-g", rate),), dict(guard or {})
    )


class EdgeCaseTests(unittest.TestCase):
    def test_zero_preamble_zero_processing(self):
        terminal = term("A", owd=3, processing=0, rate=10)
        scenario = Scenario((terminal,), (Frame("f1", "A", 10, 50),), preamble=0)
        schedule = plan(scenario)
        # rtt=6, 前导0 => 突发窗口与帧窗口同为 [6,7)
        burst = schedule.center_timetable[0]
        self.assertEqual((burst.center_start, burst.center_end), (6, 7))
        self.assertEqual(burst.grant_send_time, 0)
        self.assertEqual(burst.local_start, 3)
        self.assertTrue(replay(scenario, schedule).ok)

    def test_all_frames_dropped_when_propagation_too_long(self):
        # owd=10 => rtt=20，任何帧最早抵达右端点都大于 deadline。
        terminal = term("A", owd=10, processing=0, rate=100)
        scenario = Scenario(
            (terminal,),
            (Frame("f1", "A", 1, 5), Frame("f2", "A", 1, 8)),
            preamble=0,
        )
        schedule = plan(scenario)
        self.assertEqual(schedule.selected_frame_ids, ())
        self.assertEqual(schedule.on_time_bytes, 0)
        self.assertEqual(schedule.tail_time, 0)
        self.assertEqual(schedule.terminal_timetables["A"], ())
        report = replay(scenario, schedule)
        self.assertTrue(report.ok)
        self.assertEqual(report.scheduled_frames, 0)

    def test_partial_drop_picks_max_bytes_subset(self):
        # 两帧各自都能作为首帧如期，但时间窗不足以容纳两个突发，
        # 规划器必须保留字节更大的那帧。
        big = Terminal("BIG", 0, 0, (Gear("g", 100),), {})
        small = Terminal("SML", 0, 0, (Gear("g", 1),), {})
        frames = (
            Frame("big", "BIG", 90, 4),    # 1 时隙，帧窗口 [1,2)
            Frame("small", "SML", 3, 4),   # 3 时隙，帧窗口 [1,4)
        )
        # 任一第二突发的帧最早也要 2+1=3 才开始：big 当第二帧时右端点 4 可行，
        # 但 small 当第二帧时右端点 6 超 deadline；两帧无法同时如期。
        scenario = Scenario((big, small), frames, preamble=1)
        schedule = plan(scenario)
        self.assertEqual(schedule.selected_frame_ids, ("big",))
        self.assertEqual(schedule.on_time_bytes, 90)
        self.assertTrue(replay(scenario, schedule).ok)

    def test_three_terminal_interleaving_merges_same_terminal_burst(self):
        a = term("A", owd=2, processing=1, rate=10)
        b = term("B", owd=1, processing=0, rate=10)
        c = term("C", owd=4, processing=2, rate=10)
        frames = (
            Frame("a1", "A", 10, 200),
            Frame("b1", "B", 10, 200),
            Frame("c1", "C", 10, 200),
            Frame("a2", "A", 20, 200),
            Frame("b2", "B", 30, 200),
        )
        scenario = Scenario((a, b, c), frames, preamble=2)
        schedule = plan(scenario)
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)
        self.assertEqual(len(schedule.selected_frame_ids), 5)

        # 同一终端的帧被重排为相邻后必须合并到同一突发。
        for tid in ("A", "B"):
            bursts = schedule.terminal_timetables[tid]
            self.assertEqual(len(bursts), 1, f"终端 {tid} 应只有一次开光")
        self.assertEqual(len(schedule.terminal_timetables["C"]), 1)

        # 中心轴突发数 = 终端数 3；突发中心窗口两两不重叠。
        bursts = schedule.center_timetable
        self.assertEqual(len(bursts), 3)
        for left, right in zip(bursts, bursts[1:]):
            self.assertLessEqual(left.center_end, right.center_start)

    def test_deterministic_across_runs(self):
        a = term("A", owd=2, processing=1, rate=10)
        b = term("B", owd=1, processing=0, rate=5)
        frames = tuple(
            Frame(f"f{i}", "A" if i % 2 == 0 else "B", 7 + i, 80)
            for i in range(8)
        )
        scenario = Scenario((a, b), frames, preamble=2)
        first = plan(scenario)
        for _ in range(5):
            again = plan(scenario)
            self.assertEqual(
                first.frame_ids_in_center_order(),
                again.frame_ids_in_center_order(),
            )
            self.assertEqual(first.tail_time, again.tail_time)
            self.assertEqual(first.on_time_bytes, again.on_time_bytes)

    def test_tail_tie_break_prefers_earlier_end(self):
        # 同字节的两种顺序中，tail 更小者胜出（由回放确认 tail 即最后右端点）。
        a = term("A", owd=0, processing=0, rate=10)
        b = term("B", owd=0, processing=0, rate=10)
        frames = (
            Frame("a1", "A", 10, 100),
            Frame("b1", "B", 10, 100),
        )
        scenario = Scenario((a, b), frames, preamble=1)
        schedule = plan(scenario)
        # 两终端参数相同：首突发 [0,2)，次突发 [2,4)，tail=4 且顺序确定。
        self.assertEqual(schedule.tail_time, 4)
        self.assertEqual(len(schedule.center_timetable), 2)
        self.assertTrue(replay(scenario, schedule).ok)

    def test_period_rejects_otherwise_feasible_frame(self):
        terminal = term("A", owd=1, processing=0, rate=10)
        frame = Frame("f1", "A", 10, 100)
        tight = Scenario((terminal,), (frame,), preamble=1, period=2)
        # rtt2 + 前导1 + 帧1 = 右端点 4 > period 2
        self.assertEqual(plan(tight).selected_frame_ids, ())
        loose = Scenario((terminal,), (frame,), preamble=1, period=4)
        schedule = plan(loose)
        self.assertEqual(schedule.selected_frame_ids, ("f1",))
        self.assertLessEqual(schedule.tail_time, 4)
        self.assertTrue(replay(loose, schedule).ok)


if __name__ == "__main__":
    unittest.main()
