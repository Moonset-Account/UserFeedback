"""输入校验与边界条件测试。"""

import unittest

from power_review import (
    POWER_OFF,
    Problem,
    Reading,
    SwapEvent,
    review,
    validate,
)


def base_kwargs(**overrides):
    kwargs = dict(
        horizon=3,
        capacity=5,
        charge=[1, 1, 1],
        work_draw=2,
        standby_draw=1,
        initial_level_low=3,
        initial_level_high=3,
        gap_start=0,
        gap_end=2,
    )
    kwargs.update(overrides)
    return kwargs


class TestInputValidation(unittest.TestCase):
    def test_bad_horizon(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(horizon=0)))

    def test_bad_capacity(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(capacity=0)))

    def test_charge_length_mismatch(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(charge=[1, 1])))

    def test_negative_charge(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(charge=[1, -1, 1])))

    def test_initial_level_out_of_range(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(initial_level_low=4, initial_level_high=9)))

    def test_gap_out_of_range(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(gap_start=1, gap_end=3)))
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(gap_start=2, gap_end=1)))

    def test_required_work_implies_on(self):
        with self.assertRaises(ValueError):
            validate(
                Problem(**base_kwargs(required_work=frozenset({1})))
            )

    def test_required_minute_out_of_range(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(required_on=frozenset({3}))))

    def test_duplicate_swap_time(self):
        with self.assertRaises(ValueError):
            validate(
                Problem(
                    **base_kwargs(
                        swaps=[
                            SwapEvent(1, 2, 3),
                            SwapEvent(1, 4, 4),
                        ]
                    )
                )
            )

    def test_swap_range_out_of_capacity(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(swaps=[SwapEvent(1, 2, 9)])))

    def test_duplicate_reading_time(self):
        with self.assertRaises(ValueError):
            validate(
                Problem(
                    **base_kwargs(
                        readings=[Reading(1, 1, 2), Reading(1, 3, 4)]
                    )
                )
            )

    def test_boolean_rejected_as_integer(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(capacity=True)))

    def test_bad_initial_power(self):
        with self.assertRaises(ValueError):
            validate(Problem(**base_kwargs(initial_power="sleep")))


class TestEdgeConditions(unittest.TestCase):
    def test_horizon_one_off_only(self):
        p = Problem(**base_kwargs(
            horizon=1, charge=[0], gap_start=0, gap_end=0,
            initial_level_low=0, initial_level_high=0,
        ))
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_longest_off_run, 1)
        self.assertEqual(result.max_longest_off_run, 1)
        self.assertEqual(result.min_explanation.power, [POWER_OFF])

    def test_zero_boot_cost(self):
        p = Problem(**base_kwargs(
            boot_cost=0,
            required_on=frozenset({0, 1, 2}),
        ))
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.min_explanation
        # boot_cost=0 时开机标记仍记录开关机跳变，但不产生额外耗电
        self.assertEqual(ex.draw[0], 2)
        self.assertTrue(all(d in (1, 2) for d in ex.draw))

    def test_full_charge_discards_all_excess(self):
        p = Problem(**base_kwargs(
            capacity=5,
            initial_level_low=5,
            initial_level_high=5,
            charge=[5, 5, 5],
        ))
        result = review(p)
        self.assertTrue(result.feasible)
        ex = result.max_explanation
        self.assertEqual(ex.level_after, [5, 5, 5])

    def test_drain_to_exactly_zero_is_feasible(self):
        # 初始 3：开机额外 1 + 工作 2，恰好扣到 0
        p = Problem(**base_kwargs(
            capacity=5,
            initial_level_low=3,
            initial_level_high=3,
            charge=[0, 0, 0],
            work_draw=2,
            standby_draw=2,
            required_on=frozenset({0}),
            required_work=frozenset({0}),
        ))
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_explanation.level_after[0], 0)

    def test_drain_below_zero_is_infeasible(self):
        # 初始 1：开机额外 1 + 工作 2 => 需要 3，电量不足
        p = Problem(**base_kwargs(
            initial_level_low=1,
            initial_level_high=1,
            charge=[0, 0, 0],
            work_draw=2,
            standby_draw=2,
            required_on=frozenset({0}),
            required_work=frozenset({0}),
        ))
        result = review(p)
        self.assertFalse(result.feasible)
        self.assertIsNone(result.earliest_unsatisfiable_reading)

    def test_min_and_max_equal_when_fully_forced(self):
        p = Problem(**base_kwargs(
            capacity=10,
            initial_level_low=8,
            initial_level_high=8,
            required_on=frozenset({0, 1, 2}),
            required_work=frozenset({0, 1, 2}),
        ))
        result = review(p)
        self.assertTrue(result.feasible)
        self.assertEqual(result.min_longest_off_run, result.max_longest_off_run)

    def test_charging_while_powered_off(self):
        # 关机分钟电量只增不减（无耗电），充电照常
        p = Problem(**base_kwargs(
            capacity=10,
            initial_level_low=2,
            initial_level_high=2,
            charge=[3, 3, 3],
            work_draw=1,
            standby_draw=1,
        ))
        result = review(p)
        ex = result.max_explanation  # 全程关机
        self.assertEqual(ex.level_after, [5, 8, 10])


if __name__ == "__main__":
    unittest.main()
