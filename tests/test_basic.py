"""正常场景与极值正确性测试。"""

import unittest

from power_review import (
    MODE_STANDBY,
    MODE_WORK,
    POWER_OFF,
    POWER_ON,
    Problem,
    Reading,
    review,
)

try:
    from .brute_force import brute_force_extrema
except ImportError:
    from brute_force import brute_force_extrema


def build_basic(**overrides):
    kwargs = dict(
        horizon=5,
        capacity=10,
        charge=[2, 2, 2, 2, 2],
        work_draw=3,
        standby_draw=1,
        initial_level_low=5,
        initial_level_high=5,
        gap_start=1,
        gap_end=3,
        boot_cost=1,
        initial_power=POWER_OFF,
        required_on=frozenset({0, 4}),
    )
    kwargs.update(overrides)
    return Problem(**kwargs)


class TestBasicScenario(unittest.TestCase):
    def test_basic_extrema(self):
        result = review(build_basic())
        self.assertTrue(result.feasible)
        # 缺口 3 分钟：全程开机可行 => 最小 0；全程关机后仍能在 t=4 开机 => 最大 3
        self.assertEqual(result.min_longest_off_run, 0)
        self.assertEqual(result.max_longest_off_run, 3)

    def test_min_explanation_keeps_device_on(self):
        result = review(build_basic())
        ex = result.min_explanation
        self.assertEqual(ex.longest_off_run, 0)
        self.assertEqual(ex.power.count(POWER_OFF), 0)
        # t=0 从关机启动，产生一次开机额外耗电
        self.assertTrue(ex.boot[0])
        self.assertEqual(ex.draw[0], 3 + 1)

    def test_max_explanation_uses_full_gap_shutdown(self):
        result = review(build_basic())
        ex = result.max_explanation
        self.assertEqual(ex.longest_off_run, 3)
        self.assertEqual(ex.power[1:4], [POWER_OFF, POWER_OFF, POWER_OFF])
        # t=4 重新开机，再次产生开机额外耗电
        self.assertTrue(ex.boot[4])

    def test_charge_overflow_is_discarded(self):
        # 容量 4，初始 4，关机充电 3：多余输入丢弃，电量仍为 4
        p = Problem(
            horizon=2,
            capacity=4,
            charge=[3, 0],
            work_draw=1,
            standby_draw=1,
            initial_level_low=4,
            initial_level_high=4,
            gap_start=0,
            gap_end=1,
        )
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.max_explanation
        self.assertEqual(ex.level_after[0], 4)  # min(4, 4+3) - 0

    def test_insufficient_charge_blocks_power_on(self):
        # 电量 1，工作耗电 3，无充电：无法工作；只能关机
        p = Problem(
            horizon=2,
            capacity=5,
            charge=[0, 0],
            work_draw=3,
            standby_draw=3,
            initial_level_low=1,
            initial_level_high=1,
            gap_start=0,
            gap_end=1,
        )
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.max_explanation.power, [POWER_OFF, POWER_OFF])
        self.assertEqual(result.max_longest_off_run, 2)


class TestStateMergingRegression(unittest.TestCase):
    """同一电量下开机/关机状态不可合并，否则会漏掉关机再开机路径。"""

    def test_off_then_on_path_is_not_lost(self):
        # 复现随机交叉验证发现的缺陷：边界 3 读数要求电量 0，
        # 只有 开-关-开 的序列能恰好把电量耗到 0。
        p = Problem(
            horizon=8,
            capacity=6,
            charge=[3, 0, 0, 2, 0, 0, 2, 3],
            work_draw=1,
            standby_draw=1,
            boot_cost=2,
            initial_level_low=4,
            initial_level_high=6,
            initial_power=POWER_OFF,
            gap_start=0,
            gap_end=5,
            required_on=frozenset({6, 7}),
            required_work=frozenset({6, 7}),
            readings=[
                Reading(time=0, low=5, high=6),
                Reading(time=1, low=0, high=6),
                Reading(time=3, low=0, high=0),
            ],
        )
        result = review(p)
        self.assertTrue(result.feasible)
        bmin, bmax = brute_force_extrema(p)
        self.assertEqual(result.min_longest_off_run, bmin)
        self.assertEqual(result.max_longest_off_run, bmax)
        # 解释中确实存在开-关-开的跳变
        ex = result.min_explanation
        self.assertIn(True, ex.boot)


class TestGapBoundary(unittest.TestCase):
    def test_zero_sized_gap(self):
        p = build_basic(gap_start=2, gap_end=2, required_on=frozenset({0, 2, 4}))
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_longest_off_run, 0)
        self.assertEqual(result.max_longest_off_run, 0)

    def test_off_minutes_outside_gap_are_not_counted(self):
        # 缺口只有 t=2；t=1 关机不计入统计
        p = build_basic(gap_start=2, gap_end=2)
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.max_explanation
        self.assertEqual(ex.power[2], POWER_OFF)
        self.assertEqual(ex.longest_off_run, 1)

    def test_gap_covers_whole_horizon(self):
        p = Problem(
            horizon=4,
            capacity=6,
            charge=[1, 1, 1, 1],
            work_draw=2,
            standby_draw=1,
            initial_level_low=3,
            initial_level_high=3,
            gap_start=0,
            gap_end=3,
        )
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_longest_off_run, 0)  # 全程开机可行
        self.assertEqual(result.max_longest_off_run, 4)  # 全程关机可行

    def test_required_on_forces_zero_inside_gap(self):
        p = build_basic(required_on=frozenset(range(5)))
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_longest_off_run, 0)
        self.assertEqual(result.max_longest_off_run, 0)


class TestModesAndBoot(unittest.TestCase):
    def test_required_work_uses_work_draw(self):
        p = build_basic(required_on=frozenset(range(5)),
                        required_work=frozenset({2}))
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.min_explanation
        self.assertEqual(ex.mode[2], MODE_WORK)
        self.assertEqual(ex.draw[2], 3)

    def test_boot_cost_on_every_off_to_on_transition(self):
        p = build_basic()
        ex = review(p).max_explanation
        # t=0 初始关机 -> 开机；t=4 关机 -> 开机
        self.assertEqual([i for i, b in enumerate(ex.boot) if b], [0, 4])
        self.assertEqual(ex.draw[4], 3 + 1)

    def test_initial_on_has_no_boot_cost(self):
        p = build_basic(initial_power=POWER_ON)
        ex = review(p).min_explanation
        self.assertFalse(ex.boot[0])
        self.assertEqual(ex.draw[0], 3)

    def test_standby_cheaper_than_work(self):
        p = build_basic(required_on=frozenset(range(5)))
        ex = review(p).min_explanation
        # 非强制工作分钟可以选择待机
        self.assertIn(MODE_STANDBY, ex.mode)


class TestExplanationConsistency(unittest.TestCase):
    def test_sequences_are_fully_consistent(self):
        p = build_basic()
        result = review(p)
        for ex in (result.min_explanation, result.max_explanation):
            self.assertEqual(len(ex.power), p.horizon)
            self.assertEqual(len(ex.level_after), p.horizon)
            self.assertEqual(len(ex.level_before), p.horizon)
            level = ex.level_before[0]
            for t in range(p.horizon):
                self.assertEqual(ex.level_before[t], level)
                charged = min(p.capacity, level + p.charge[t])
                self.assertEqual(ex.level_after[t], charged - ex.draw[t])
                level = ex.level_after[t]
                if ex.power[t] == POWER_OFF:
                    self.assertEqual(ex.draw[t], 0)
                    self.assertFalse(ex.boot[t])
                    self.assertEqual(ex.mode[t], POWER_OFF)
                else:
                    self.assertIn(ex.mode[t], (MODE_WORK, MODE_STANDBY))


if __name__ == "__main__":
    unittest.main()
