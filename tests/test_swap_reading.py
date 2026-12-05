"""换电事件、表头读数及其交错场景测试。"""

import unittest

from power_review import (
    POWER_OFF,
    POWER_ON,
    Problem,
    Reading,
    ReviewResult,
    SwapEvent,
    review,
)

try:  # 作为包内模块导入
    from .brute_force import brute_force_extrema
except ImportError:  # unittest discover -s tests 时的顶层模块导入
    from brute_force import brute_force_extrema


class TestSwapEvents(unittest.TestCase):
    def test_swap_forces_power_off_and_boot_after(self):
        p = Problem(
            horizon=4,
            capacity=10,
            charge=[1, 1, 1, 1],
            work_draw=2,
            standby_draw=1,
            initial_level_low=5,
            initial_level_high=5,
            gap_start=0,
            gap_end=3,
            required_on=frozenset({0, 2, 3}),
            swaps=[SwapEvent(time=2, low=8, high=8)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.min_explanation
        self.assertTrue(ex.swapped[2])
        self.assertEqual(ex.swap_level[2], 8)
        # 换电后首次开机需要额外耗电
        self.assertTrue(ex.boot[2])
        self.assertEqual(ex.level_before[2], 8)

    def test_swap_battery_range_is_optimization_variable(self):
        # 换上的电池电量可取 2..6；t2 强制工作（耗电 4+开机 1=5），
        # 只有新电池 >=5 才可行，可行解必然挑高电量。
        p = Problem(
            horizon=3,
            capacity=10,
            charge=[0, 0, 0],
            work_draw=4,
            standby_draw=4,
            boot_cost=1,
            initial_level_low=3,
            initial_level_high=3,
            gap_start=0,
            gap_end=2,
            swaps=[SwapEvent(time=1, low=2, high=6)],
            required_on=frozenset({2}),
            required_work=frozenset({2}),
        )
        result = review(p)
        self.assertTrue(result.feasible)
        # 仅 5、6 两档电池可行；任意可行解释的换电电量都 >=5
        self.assertGreaterEqual(result.max_explanation.swap_level[1], 5)
        self.assertGreaterEqual(result.min_explanation.swap_level[1], 5)
        self.assertLessEqual(result.max_explanation.swap_level[1], 6)

    def test_swap_at_boundary_zero(self):
        p = Problem(
            horizon=3,
            capacity=8,
            charge=[1, 1, 1],
            work_draw=2,
            standby_draw=1,
            initial_level_low=0,
            initial_level_high=0,
            gap_start=0,
            gap_end=2,
            swaps=[SwapEvent(time=0, low=5, high=5)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.min_explanation
        self.assertTrue(ex.swapped[0])
        self.assertEqual(ex.level_before[0], 5)

    def test_swap_at_final_boundary(self):
        p = Problem(
            horizon=2,
            capacity=8,
            charge=[0, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=4,
            initial_level_high=4,
            gap_start=0,
            gap_end=1,
            swaps=[SwapEvent(time=2, low=1, high=3)],
            readings=[Reading(time=2, low=2, high=2)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.min_explanation
        # 读数约束的是换电后的新电量；换电发生在最终边界，无对应分钟
        self.assertEqual(ex.swap_level[2], 2)
        # min 极值轨迹全程开机：t0 扣 work1+boot1 => 2，t1 扣 work1 => 1
        self.assertEqual(ex.level_after, [2, 1])
        # 最终边界没有分钟，swapped 标记长度仍为 horizon
        self.assertEqual(len(ex.swapped), 2)

    def test_swap_and_reading_same_boundary(self):
        # 读数约束换电后的电量；区间不相交 => 无解
        p = Problem(
            horizon=2,
            capacity=8,
            charge=[0, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=4,
            initial_level_high=4,
            gap_start=0,
            gap_end=1,
            swaps=[SwapEvent(time=1, low=1, high=2)],
            readings=[Reading(time=1, low=5, high=6)],
        )
        result = review(p)
        self.assertFalse(result.feasible)
        self.assertEqual(result.earliest_unsatisfiable_reading.time, 1)


class TestReadings(unittest.TestCase):
    def test_earliest_unsatisfiable_reading_is_reported(self):
        p = Problem(
            horizon=4,
            capacity=5,
            charge=[0, 0, 0, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=3,
            initial_level_high=3,
            gap_start=0,
            gap_end=3,
            readings=[
                Reading(time=1, low=3, high=3),   # 关机可满足
                Reading(time=2, low=5, high=5),   # 容量内：关机只维持 3，无法到 5
                Reading(time=3, low=0, high=0),
            ],
        )
        result = review(p)
        self.assertFalse(result.feasible)
        self.assertEqual(result.earliest_unsatisfiable_reading.time, 2)

    def test_reading_inside_gap_restricts_trajectory(self):
        p = Problem(
            horizon=4,
            capacity=10,
            charge=[1, 1, 1, 1],
            work_draw=2,
            standby_draw=1,
            initial_level_low=4,
            initial_level_high=4,
            gap_start=0,
            gap_end=3,
            readings=[Reading(time=2, low=6, high=6)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        for ex in (result.min_explanation, result.max_explanation):
            self.assertEqual(ex.level_after[1], 6)

    def test_infeasible_without_reading_returns_none_reading(self):
        # 必须工作但电量不足，且无读数
        p = Problem(
            horizon=2,
            capacity=5,
            charge=[0, 0],
            work_draw=5,
            standby_draw=5,
            initial_level_low=1,
            initial_level_high=1,
            gap_start=0,
            gap_end=1,
            required_on=frozenset({0}),
            required_work=frozenset({0}),
        )
        result = review(p)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.earliest_unsatisfiable_reading)

    def test_reading_at_boundary_zero(self):
        p = Problem(
            horizon=2,
            capacity=5,
            charge=[0, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=2,
            initial_level_high=4,
            gap_start=0,
            gap_end=1,
            readings=[Reading(time=0, low=3, high=3)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_explanation.level_before[0], 3)

    def test_impossible_reading_at_boundary_zero(self):
        p = Problem(
            horizon=2,
            capacity=5,
            charge=[0, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=2,
            initial_level_high=4,
            gap_start=0,
            gap_end=1,
            readings=[Reading(time=0, low=5, high=5)],
        )
        result = review(p)
        self.assertFalse(result.feasible)
        self.assertEqual(result.earliest_unsatisfiable_reading.time, 0)


class TestInterleavedScenarios(unittest.TestCase):
    def test_multiple_swaps_with_readings(self):
        p = Problem(
            horizon=6,
            capacity=12,
            charge=[1, 0, 2, 1, 0, 1],
            work_draw=3,
            standby_draw=2,
            boot_cost=1,
            initial_level_low=6,
            initial_level_high=6,
            initial_power=POWER_ON,
            gap_start=1,
            gap_end=4,
            required_on=frozenset({0, 5}),
            swaps=[
                SwapEvent(time=2, low=4, high=9),
                SwapEvent(time=4, low=7, high=7),
            ],
            readings=[
                Reading(time=1, low=3, high=8),
                Reading(time=4, low=7, high=7),
                Reading(time=6, low=2, high=12),
            ],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        self._assert_result_matches_brute_force(p, result)

    def test_swap_inside_gap_splits_off_runs(self):
        # 缺口 t=1..4，换电在边界 3；换电前后关机段被换电边界分隔统计
        p = Problem(
            horizon=6,
            capacity=8,
            charge=[0, 1, 1, 1, 1, 0],
            work_draw=2,
            standby_draw=1,
            initial_level_low=5,
            initial_level_high=5,
            gap_start=1,
            gap_end=4,
            required_on=frozenset({0, 5}),
            swaps=[SwapEvent(time=3, low=3, high=6)],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        self._assert_result_matches_brute_force(p, result)

    def _assert_result_matches_brute_force(self, p: Problem, result: ReviewResult):
        bmin, bmax = brute_force_extrema(p)
        self.assertIsNotNone(bmin)
        self.assertEqual(result.min_longest_off_run, bmin)
        self.assertEqual(result.max_longest_off_run, bmax)


if __name__ == "__main__":
    unittest.main()
