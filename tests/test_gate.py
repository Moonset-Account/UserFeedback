"""GateSchedule 的离线单元测试：周期、相位与跨周期拼接。"""

import unittest

from gatesim import GateSchedule


class GateScheduleTest(unittest.TestCase):
    def test_wraparound_segments_merge_into_one_window(self):
        # 周期 10：[0,3) 与 [8,10) 在周期首尾拼接为同一连续窗口
        gate = GateSchedule(period=10, phase=0, intervals=[(0, 3), (8, 10)])
        self.assertTrue(gate.is_open(9))
        self.assertTrue(gate.is_open(10))
        self.assertFalse(gate.is_open(7))

        # 拼接后的两个连续窗口：[-2,3) 与 [8,13)
        # 尾部段 [8,10) 与下一周期头部 [10,13) 拼成 [8,13)
        self.assertEqual(gate.window_containing(9), (8, 13))
        self.assertEqual(gate.window_containing(10), (8, 13))
        self.assertEqual(gate.window_containing(12), (8, 13))
        # 上一周期尾部 [-2,0) 与本周期头部 [0,3) 拼成 [-2,3)
        self.assertEqual(gate.window_containing(0), (-2, 3))
        self.assertEqual(gate.window_containing(-1), (-2, 3))

        # 中间闭合段
        self.assertIsNone(gate.window_containing(4))
        self.assertEqual(gate.next_open(4), 8)
        self.assertEqual(gate.next_open(13), 18)

    def test_phase_shifts_the_cycle_origin(self):
        gate = GateSchedule(period=10, phase=5, intervals=[(0, 4)])
        # 周期起点为绝对时刻 5、15、25 ...
        self.assertTrue(gate.is_open(15))
        self.assertFalse(gate.is_open(19))
        self.assertEqual(gate.window_containing(16), (15, 19))
        # t=4 落在以 -5 为起点的周期（偏移 9），门关闭
        self.assertFalse(gate.is_open(4))
        self.assertEqual(gate.next_open(4), 5)

    def test_non_wrapping_window_keeps_its_bounds(self):
        gate = GateSchedule(period=20, phase=0, intervals=[(4, 9)])
        self.assertEqual(gate.window_containing(5), (4, 9))
        self.assertIsNone(gate.window_containing(9))  # 半开区间，9 已关闭
        self.assertEqual(gate.next_open(9), 24)
        self.assertEqual(gate.next_open(3), 4)
        self.assertEqual(gate.next_open(5), 5)  # 已在开放中

    def test_always_open_is_unbounded(self):
        gate = GateSchedule(period=8, phase=3, intervals=[(0, 8)])
        self.assertTrue(gate.always_open)
        self.assertTrue(gate.is_open(-100))
        self.assertEqual(gate.window_containing(7), (None, None))
        self.assertEqual(gate.next_open(7), 7)

    def test_never_open(self):
        gate = GateSchedule(period=8, phase=0, intervals=[])
        self.assertFalse(gate.is_open(0))
        self.assertIsNone(gate.window_containing(0))
        self.assertIsNone(gate.next_open(0))

    def test_touching_and_overlapping_intervals_are_merged(self):
        gate = GateSchedule(
            period=20, phase=0, intervals=[(2, 5), (5, 8), (7, 10)]
        )
        self.assertEqual(gate.window_containing(4), (2, 10))

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            GateSchedule(period=0, phase=0, intervals=[(0, 1)])
        with self.assertRaises(ValueError):
            GateSchedule(period=10, phase=0, intervals=[(5, 3)])
        with self.assertRaises(ValueError):
            GateSchedule(period=10, phase=0, intervals=[(8, 11)])


if __name__ == "__main__":
    unittest.main()
