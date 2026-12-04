"""下界、不可行结论、输入校验，以及与穷举法的随机对拍。"""

import itertools
import random
import unittest

from modulo_scheduler import (
    Dependence,
    Operation,
    Problem,
    Reservation as R,
    lower_bounds,
    solve,
)
from modulo_scheduler.scheduler import solve_fixed_ii, verify_schedule


def brute_force(problem: Problem, ii: int) -> dict[str, int] | None:
    """小规模穷举：枚举窗口内全部起始拍组合，返回第一个可行解。"""
    names = [op.name for op in problem.operations]
    for combo in itertools.product(range(problem.window), repeat=len(names)):
        start = dict(zip(names, combo))
        # verify_schedule 返回违规列表，空列表才表示该组合可行
        if verify_schedule(problem, ii, start):
            continue
        return start
    return None


class TestInfeasibility(unittest.TestCase):
    def test_zero_distance_cycle_is_hard_infeasible(self):
        problem = Problem(
            operations=(
                Operation("A", latency=1),
                Operation("B", latency=1),
            ),
            dependences=(
                Dependence("A", "B", distance=0),
                Dependence("B", "A", distance=0),
            ),
            window=4,
            min_ii=1,
            max_ii=8,
        )
        bounds = lower_bounds(problem)
        self.assertTrue(bounds["hard_infeasible"])
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertIn("距离为 0 的环", result.reason)
        # 任何 II 下固定 II 求解都应失败
        for ii in range(1, 9):
            self.assertIsNone(solve_fixed_ii(problem, ii))

    def test_zero_distance_self_loop_is_infeasible(self):
        problem = Problem(
            operations=(Operation("A", latency=1),),
            dependences=(Dependence("A", "A", distance=0),),
            window=3,
            min_ii=1,
            max_ii=3,
        )
        self.assertFalse(solve(problem).feasible)

    def test_no_feasible_schedule_within_range_reports_infeasible(self):
        # 三个操作抢单容量同单元，II 上限只有 2：资源下界 3 已超过上限
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 0),)),
                Operation("C", latency=1, reservations=(R("FU0", 0),)),
            ),
            dependences=(),
            window=4,
            min_ii=1,
            max_ii=2,
        )
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertEqual(result.resource_mii, 3)
        self.assertIn("max_ii", result.reason)

    def test_exhaustion_infeasible_when_window_too_tight_but_ii_in_range(self):
        # 资源/递归下界都允许（II=3 在区间内），但 window=1 迫使两个操作同槽碰撞
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 0),)),
            ),
            dependences=(),
            window=1,
            min_ii=3,
            max_ii=4,
        )
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertIn("不存在", result.reason)


class TestLowerBounds(unittest.TestCase):
    def test_recurrence_mii_multi_cycle(self):
        # 环1: A->B(lat2,d1) B->A(lat2,d1): 4/2=2
        # 环2: C 自环(lat5,d2): ceil(5/2)=3
        problem = Problem(
            operations=(
                Operation("A", latency=2),
                Operation("B", latency=2),
                Operation("C", latency=5),
            ),
            dependences=(
                Dependence("A", "B", distance=1),
                Dependence("B", "A", distance=1),
                Dependence("C", "C", distance=2),
            ),
            window=6,
            min_ii=1,
            max_ii=6,
        )
        self.assertEqual(lower_bounds(problem)["recurrence_mii"], 3)
        result = solve(problem)
        self.assertTrue(result.feasible)
        self.assertEqual(result.ii, 3)

    def test_lower_bound_respects_min_ii_floor(self):
        problem = Problem(
            operations=(Operation("A", latency=1, reservations=(R("FU0", 0),)),),
            dependences=(),
            window=4,
            min_ii=5,
            max_ii=7,
        )
        bounds = lower_bounds(problem)
        self.assertEqual(bounds["lower_bound_ii"], 5)
        result = solve(problem)
        self.assertTrue(result.feasible)
        self.assertEqual(result.ii, 5)

    def test_result_carries_bound_breakdown(self):
        problem = Problem(
            operations=(
                Operation("A", latency=4, reservations=(R("FU0", 0), R("FU0", 1),)),
            ),
            dependences=(Dependence("A", "A", distance=1),),
            window=6,
            min_ii=1,
            max_ii=6,
        )
        result = solve(problem)
        self.assertTrue(result.feasible)
        self.assertEqual(result.recurrence_mii, 4)
        self.assertEqual(result.resource_mii, 2)
        self.assertEqual(result.lower_bound_ii, 4)
        self.assertEqual(result.ii, 4)


class TestValidation(unittest.TestCase):
    def test_too_many_operations_rejected(self):
        ops = tuple(
            Operation(f"O{i}", latency=1) for i in range(9)
        )
        with self.assertRaises(ValueError):
            Problem(operations=ops, window=4, min_ii=1, max_ii=2)

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            Problem(
                operations=(
                    Operation("A", latency=1),
                    Operation("A", latency=1),
                ),
                window=2,
                min_ii=1,
                max_ii=2,
            )

    def test_dangling_dependence_rejected(self):
        with self.assertRaises(ValueError):
            Problem(
                operations=(Operation("A", latency=1),),
                dependences=(Dependence("A", "X", distance=1),),
                window=2,
                min_ii=1,
                max_ii=2,
            )

    def test_bad_reservation_and_ii_ranges(self):
        with self.assertRaises(ValueError):
            R("FU0", offset=-1)
        with self.assertRaises(ValueError):
            R("FU0", offset=0, capacity=0)
        with self.assertRaises(ValueError):
            Problem(
                operations=(Operation("A", latency=1),),
                window=2,
                min_ii=3,
                max_ii=2,
            )
        with self.assertRaises(ValueError):
            Operation("A", latency=0)
        with self.assertRaises(ValueError):
            Dependence("A", "A", distance=-1)

    def test_inconsistent_unit_capacity_rejected(self):
        # 同一单元 FU0 在不同占用段声明不同容量，属于歧义输入
        with self.assertRaises(ValueError):
            Problem(
                operations=(
                    Operation(
                        "A",
                        latency=1,
                        reservations=(
                            R("FU0", 0, capacity=1),
                            R("FU0", 1, capacity=2),
                        ),
                    ),
                ),
                window=3,
                min_ii=1,
                max_ii=2,
            )


class TestRandomizedCrossCheck(unittest.TestCase):
    """随机小规模实例：回溯求解与窗口内穷举的可行性结论必须一致。"""

    def test_random_instances_match_brute_force(self):
        rng = random.Random(20261204)
        units = ("FU0", "FU1", "FU2")
        for trial in range(200):
            n = rng.randint(1, 4)
            # 容量是单元固有属性：每个单元在本实例内固定一个容量
            unit_capacity = {u: rng.choice((1, 1, 2)) for u in units}
            ops = []
            for i in range(n):
                reservations = []
                for _ in range(rng.randrange(0, 4)):
                    unit = units[rng.randrange(len(units))]
                    reservations.append(
                        R(unit, rng.randrange(0, 6), capacity=unit_capacity[unit])
                    )
                ops.append(
                    Operation(
                        f"O{i}",
                        latency=rng.randint(1, 5),
                        reservations=tuple(reservations),
                    )
                )
            deps = []
            for _ in range(rng.randrange(0, n + 2)):
                src = rng.randrange(n)
                dst = rng.randrange(n)
                deps.append(
                    Dependence(
                        f"O{src}",
                        f"O{dst}",
                        distance=rng.randrange(0, 3),
                        latency=rng.choice((None, None, rng.randint(1, 5))),
                    )
                )
            window = rng.randint(1, 5)
            max_ii = rng.randint(1, 5)
            try:
                problem = Problem(
                    operations=tuple(ops),
                    dependences=tuple(deps),
                    window=window,
                    min_ii=1,
                    max_ii=max_ii,
                )
            except ValueError:
                continue

            result = solve(problem)
            # 对区间内每个 II 单独对拍
            for ii in range(1, max_ii + 1):
                got = solve_fixed_ii(problem, ii)
                expected = brute_force(problem, ii)
                self.assertEqual(
                    got is None,
                    expected is None,
                    msg=f"trial={trial} ii={ii} got={got} expected={expected}",
                )
                if got is not None:
                    self.assertEqual(verify_schedule(problem, ii, got), [])

            if result.feasible:
                # solve 给出的 II 必须是区间内最小可行值
                for smaller in range(1, result.ii):
                    self.assertIsNone(
                        solve_fixed_ii(problem, smaller),
                        msg=f"trial={trial} 找到更小可行 II={smaller}",
                    )
                self.assertEqual(
                    verify_schedule(
                        problem, result.ii, result.start_times
                    ),
                    [],
                )
            else:
                for ii in range(1, max_ii + 1):
                    self.assertIsNone(solve_fixed_ii(problem, ii))


if __name__ == "__main__":
    unittest.main()
