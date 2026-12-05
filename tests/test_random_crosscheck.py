"""随机小规模合成实例：DP 结果与独立暴力枚举器交叉验证。"""

import random
import unittest

from power_review import Problem, Reading, SwapEvent, review

try:
    from .brute_force import brute_force_extrema
    from .explanation_checker import validate_explanation
except ImportError:
    from brute_force import brute_force_extrema
    from explanation_checker import validate_explanation


def random_problem(rng: random.Random) -> Problem:
    horizon = rng.randint(3, 7)
    capacity = rng.randint(3, 7)
    charge = [rng.randint(0, 3) for _ in range(horizon)]
    work_draw = rng.randint(1, 3)
    standby_draw = rng.randint(0, work_draw)
    boot_cost = rng.randint(0, 2)

    gap_start = rng.randint(0, horizon - 1)
    gap_end = rng.randint(gap_start, horizon - 1)

    # 日志分钟必须开机：从缺口外挑选
    outside = [t for t in range(horizon) if not (gap_start <= t <= gap_end)]
    required_on = frozenset(rng.sample(outside, rng.randint(0, len(outside))))
    required_work = frozenset(
        rng.sample(sorted(required_on), rng.randint(0, len(required_on)))
    )

    swaps = []
    for t in rng.sample(range(horizon + 1), rng.randint(0, min(2, horizon + 1))):
        low = rng.randint(0, capacity)
        high = rng.randint(low, capacity)
        swaps.append(SwapEvent(time=t, low=low, high=high))

    readings = []
    for t in rng.sample(range(horizon + 1), rng.randint(0, min(3, horizon + 1))):
        low = rng.randint(0, capacity)
        high = rng.randint(low, capacity)
        readings.append(Reading(time=t, low=low, high=high))

    init_low = rng.randint(0, capacity)
    init_high = rng.randint(init_low, capacity)

    return Problem(
        horizon=horizon,
        capacity=capacity,
        charge=charge,
        work_draw=work_draw,
        standby_draw=standby_draw,
        boot_cost=boot_cost,
        initial_level_low=init_low,
        initial_level_high=init_high,
        initial_power=rng.choice(("on", "off")),
        gap_start=gap_start,
        gap_end=gap_end,
        required_on=required_on,
        required_work=required_work,
        swaps=swaps,
        readings=readings,
    )


class TestRandomCrossValidation(unittest.TestCase):
    def test_matches_brute_force_across_seeds(self):
        rng = random.Random(20261206)
        checked = 0
        infeasible = 0
        for _ in range(120):
            p = random_problem(rng)
            result = review(p)
            bmin, bmax = brute_force_extrema(p)

            if bmin is None:
                infeasible += 1
                self.assertFalse(result.feasible)
                continue

            self.assertTrue(result.feasible)
            self.assertEqual(result.min_longest_off_run, bmin)
            self.assertEqual(result.max_longest_off_run, bmax)
            self.assertLessEqual(
                result.min_longest_off_run, result.max_longest_off_run
            )
            validate_explanation(
                p, result.min_explanation, result.min_longest_off_run
            )
            validate_explanation(
                p, result.max_explanation, result.max_longest_off_run
            )
            checked += 1

        self.assertGreater(checked, 0)
        # 确认随机套件确实覆盖到了不可行实例
        self.assertGreater(infeasible, 0)


if __name__ == "__main__":
    unittest.main()
