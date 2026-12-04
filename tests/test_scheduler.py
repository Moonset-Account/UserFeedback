"""核心求解场景：最小 II 搜索、依赖、资源与窗口约束。"""

import unittest

from modulo_scheduler import (
    Dependence,
    Operation,
    Problem,
    Reservation as R,
    build_playback,
    lower_bounds,
    solve,
    verify_schedule,
)


def _check_result(testcase: unittest.TestCase, problem: Problem, result, ii: int) -> None:
    """对成功结果做独立复核：约束校验 + 多迭代回放必须全部通过。"""
    testcase.assertTrue(result.feasible, msg=result.reason)
    testcase.assertEqual(result.ii, ii)
    testcase.assertIsNotNone(result.start_times)
    testcase.assertEqual(
        set(result.start_times), {op.name for op in problem.operations}
    )
    for base in result.start_times.values():
        testcase.assertIn(base, range(problem.window))
    testcase.assertEqual(verify_schedule(problem, ii, result.start_times), [])
    report = build_playback(problem, ii, result.start_times)
    testcase.assertTrue(report.valid, msg=str(report.violations))
    testcase.assertEqual(report.violations, ())


class TestBasicScheduling(unittest.TestCase):
    def test_loop_carried_feedback_requires_ii_two(self):
        # A -> B 同迭代延迟 1；B -> A 跨 1 代延迟 1，环和为 2 / 距离和 1 => RecMII=2。
        # 两个操作使用不同单元，资源下界为 1。
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU1", 0),)),
            ),
            dependences=(
                Dependence("A", "B", distance=0),
                Dependence("B", "A", distance=1),
            ),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        result = solve(problem)
        _check_result(self, problem, result, 2)
        self.assertEqual(result.recurrence_mii, 2)
        self.assertEqual(result.resource_mii, 1)
        # II=1 必然不可行（数据就绪都满足不了）
        from modulo_scheduler.scheduler import solve_fixed_ii

        self.assertIsNone(solve_fixed_ii(problem, 1))
        # 回放里必须能看到循环首尾反馈的两代生产者/消费者
        report = build_playback(problem, result.ii, result.start_times)
        checked_feedback = False
        for k in range(1, len(report.iterations)):
            t_b = result.start_times["B"] + (k - 1) * 2
            t_a = result.start_times["A"] + k * 2
            # B(iter k-1) 产出后至少 1 拍，A(iter k) 才能发射
            self.assertGreaterEqual(t_a - t_b, 1)
            checked_feedback = True
        self.assertTrue(checked_feedback)

    def test_intra_iteration_only_achieves_ii_one(self):
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU1", 0),)),
            ),
            dependences=(Dependence("A", "B", distance=0),),
            window=4,
            min_ii=1,
            max_ii=2,
        )
        result = solve(problem)
        _check_result(self, problem, result, 1)
        self.assertGreaterEqual(result.start_times["B"], result.start_times["A"] + 1)
        self.assertEqual(lower_bounds(problem)["recurrence_mii"], 1)

    def test_self_loop_distance_one(self):
        # 自环延迟 3、距离 1：RecMII=3。
        problem = Problem(
            operations=(Operation("A", latency=3, reservations=(R("FU0", 0),)),),
            dependences=(Dependence("A", "A", distance=1),),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        bounds = lower_bounds(problem)
        self.assertEqual(bounds["recurrence_mii"], 3)
        self.assertFalse(bounds["hard_infeasible"])
        result = solve(problem)
        _check_result(self, problem, result, 3)

        # 上限低于下界：不可行并给出结论
        capped = Problem(
            operations=problem.operations,
            dependences=problem.dependences,
            window=4,
            min_ii=1,
            max_ii=2,
        )
        capped_result = solve(capped)
        self.assertFalse(capped_result.feasible)
        self.assertEqual(capped_result.lower_bound_ii, 3)
        self.assertIn("max_ii", capped_result.reason)

    def test_self_loop_distance_two_spreads_over_two_iterations(self):
        # 延迟 3、距离 2：2*II >= 3 -> II>=2
        problem = Problem(
            operations=(Operation("A", latency=3, reservations=(R("FU0", 0),)),),
            dependences=(Dependence("A", "A", distance=2),),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        self.assertEqual(lower_bounds(problem)["recurrence_mii"], 2)
        result = solve(problem)
        _check_result(self, problem, result, 2)

    def test_minimum_ii_is_searched_from_lower_bound(self):
        # 两个操作抢同一个单元、各自只在 offset 0 占用：ResMII=2
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 0),)),
            ),
            dependences=(),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        bounds = lower_bounds(problem)
        self.assertEqual(bounds["resource_mii"], 2)
        result = solve(problem)
        _check_result(self, problem, result, 2)
        slots = {result.start_times[name] % 2 for name in ("A", "B")}
        self.assertEqual(len(slots), 2)


class TestResourceAndWindow(unittest.TestCase):
    def test_window_too_tight_makes_schedule_infeasible(self):
        # 同单元两个操作需要不同模数槽；window=1 时起始拍只能都是 0
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 0),)),
            ),
            dependences=(),
            window=1,
            min_ii=2,
            max_ii=4,
        )
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertIn("不存在", result.reason)

    def test_eight_operations_window_boundary(self):
        # 题面上限：8 个操作、无依赖、同单元，II=8，window=8，每个槽一个操作
        ops = tuple(
            Operation(f"O{i}", latency=1, reservations=(R("FU0", 0),))
            for i in range(8)
        )
        problem = Problem(
            operations=ops,
            dependences=(),
            window=8,
            min_ii=1,
            max_ii=8,
        )
        result = solve(problem)
        _check_result(self, problem, result, 8)
        self.assertEqual(len(set(result.start_times.values())), 8)

    def test_capacity_two_allows_sharing(self):
        # 容量 2 的单元，II=1 一拍可容纳两个操作
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0, capacity=2),)),
                Operation("B", latency=1, reservations=(R("FU0", 0, capacity=2),)),
            ),
            dependences=(),
            window=2,
            min_ii=1,
            max_ii=2,
        )
        self.assertEqual(lower_bounds(problem)["resource_mii"], 1)
        result = solve(problem)
        _check_result(self, problem, result, 1)

    def test_reservation_tail_wraps_across_period(self):
        # A 在 offset 0 与 offset 3 占用同单元，占用段跨周期尾。
        # II=1：两槽都为 0，自撞；II=2：槽 0/1 错开，可行；
        # II=3：槽 0 与 3%3=0 自撞，无解。
        problem = Problem(
            operations=(
                Operation(
                    "A",
                    latency=1,
                    reservations=(R("FU0", 0), R("FU0", 3)),
                ),
            ),
            dependences=(),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        from modulo_scheduler.scheduler import solve_fixed_ii

        self.assertIsNone(solve_fixed_ii(problem, 1))
        self.assertIsNone(solve_fixed_ii(problem, 3))
        result = solve(problem)
        _check_result(self, problem, result, 2)
        # 回放时间线里 offset 3 的占用必须出现，且同拍不超过容量
        report = build_playback(problem, 2, result.start_times)
        times = {step.absolute_time for step in report.steps if step.unit == "FU0"}
        self.assertIn(result.start_times["A"] + 3, times)
        for by_time in report.resource_timeline.values():
            for users in by_time.values():
                self.assertLessEqual(len(users), 1)

    def test_cross_generation_modulo_collision_raises_ii(self):
        # 三个操作分别在 offset 0/2/4 占用同单元：
        # II=2 时全部落到偶数槽 -> 槽 0 三重碰撞；II=3 才能错开。
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 2),)),
                Operation("C", latency=1, reservations=(R("FU0", 4),)),
            ),
            dependences=(),
            window=6,
            min_ii=1,
            max_ii=6,
        )
        from modulo_scheduler.scheduler import solve_fixed_ii

        self.assertIsNone(solve_fixed_ii(problem, 2))
        result = solve(problem)
        _check_result(self, problem, result, 3)

        # 手工构造一个在 II=2 下隔代碰撞的排程，回放必须抓出来
        bad_start = {"A": 0, "B": 0, "C": 0}
        report = build_playback(problem, 2, bad_start)
        self.assertFalse(report.valid)
        self.assertTrue(any("回放碰撞" in v for v in report.violations))

    def test_explicit_edge_latency_overrides_operation_latency(self):
        # 操作 latency=1，但自环边显式要求 4 拍、距离 1：RecMII=4
        problem = Problem(
            operations=(Operation("A", latency=1),),
            dependences=(Dependence("A", "A", distance=1, latency=4),),
            window=5,
            min_ii=1,
            max_ii=5,
        )
        self.assertEqual(lower_bounds(problem)["recurrence_mii"], 4)
        result = solve(problem)
        _check_result(self, problem, result, 4)


if __name__ == "__main__":
    unittest.main()
