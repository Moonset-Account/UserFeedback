"""多迭代回放与独立校验器测试：循环首尾反馈、隔代碰撞、违规检出。"""

import unittest

from modulo_scheduler import (
    Dependence,
    Operation,
    Problem,
    Reservation as R,
    build_playback,
    solve,
    verify_schedule,
)


class TestPlayback(unittest.TestCase):
    def setUp(self) -> None:
        # 两代反馈 + 同单元隔代碰撞风险的标准场景
        self.problem = Problem(
            operations=(
                Operation("A", latency=2, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU0", 1),)),
            ),
            dependences=(
                Dependence("A", "B", distance=0),
                Dependence("B", "A", distance=1),
            ),
            window=4,
            min_ii=1,
            max_ii=4,
        )
        self.result = solve(self.problem)
        self.assertTrue(self.result.feasible, msg=self.result.reason)
        self.ii = self.result.ii

    def test_playback_expands_requested_iterations(self):
        report = build_playback(self.problem, self.ii, self.result.start_times, iterations=6)
        self.assertEqual(report.iterations, tuple(range(6)))
        self.assertTrue(report.valid)
        # 每代每个 reservation 一个事件：2 操作 * 1 占用 * 6 代
        self.assertEqual(len(report.steps), 12)
        for k in range(6):
            self.assertTrue(any(step.iteration == k for step in report.steps))

    def test_playback_checks_loop_carried_feedback_across_generations(self):
        report = build_playback(self.problem, self.ii, self.result.start_times)
        self.assertTrue(report.valid, msg=str(report.violations))
        s = self.result.start_times
        # B(iter k-1) -> A(iter k) 的反馈在展开时间线上逐代成立
        for k in range(1, len(report.iterations)):
            t_produce = s["B"] + (k - 1) * self.ii
            t_consume = s["A"] + k * self.ii
            self.assertGreaterEqual(t_consume - t_produce, 1)
        # 同迭代 A -> B 也逐代成立（latency 2）
        for k in report.iterations:
            self.assertGreaterEqual(
                s["B"] + k * self.ii - (s["A"] + k * self.ii), 2
            )

    def test_playback_detects_dependence_violation_from_mutated_schedule(self):
        # A 放在窗口最后一拍、B 放在第 0 拍，必然违反同迭代 A->B(latency 2)
        bad = {"A": self.problem.window - 1, "B": 0}
        errors = verify_schedule(self.problem, self.ii, bad)
        self.assertTrue(errors)
        report = build_playback(self.problem, self.ii, bad)
        self.assertFalse(report.valid)
        self.assertTrue(
            any("依赖" in v for v in report.violations),
            msg=str(report.violations),
        )

    def test_playback_detects_out_of_window_base(self):
        bad = dict(self.result.start_times)
        bad["A"] = self.problem.window
        errors = verify_schedule(self.problem, self.ii, bad)
        self.assertTrue(any("窗口" in e for e in errors))

    def test_playback_detects_cross_generation_resource_collision(self):
        # 两操作同单元、offset 同为 0，II=2 却给相同起始拍 -> 隔代同槽碰撞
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
        bad = {"A": 0, "B": 0}
        report = build_playback(problem, 2, bad, iterations=5)
        self.assertFalse(report.valid)
        collision_msgs = [v for v in report.violations if "回放碰撞" in v]
        self.assertTrue(collision_msgs)
        # 碰撞在每一代的同一模数槽重复出现
        self.assertGreaterEqual(len(collision_msgs), 4)
        # 时间线里同一拍记录了两个占用者
        merged = [
            users
            for by_time in report.resource_timeline.values()
            for users in by_time.values()
            if len(users) > 1
        ]
        self.assertTrue(merged)

    def test_default_iteration_count_covers_large_offsets(self):
        problem = Problem(
            operations=(
                Operation(
                    "A",
                    latency=1,
                    reservations=(R("FU0", 0), R("FU0", 10)),
                ),
            ),
            dependences=(),
            window=3,
            min_ii=1,
            max_ii=3,
        )
        result = solve(problem)
        self.assertTrue(result.feasible)
        report = build_playback(problem, result.ii, result.start_times)
        self.assertTrue(report.valid)
        # 自动迭代数足以覆盖 offset 10 的跨周期尾占用
        self.assertGreaterEqual(len(report.iterations), 4)
        latest = max(step.absolute_time for step in report.steps)
        self.assertGreaterEqual(latest, 10)

    def test_playback_rejects_bad_iteration_argument(self):
        with self.assertRaises(ValueError):
            build_playback(
                self.problem, self.ii, self.result.start_times, iterations=0
            )


class TestVerifier(unittest.TestCase):
    def test_verify_rejects_missing_operation(self):
        problem = Problem(
            operations=(
                Operation("A", latency=1),
                Operation("B", latency=1),
            ),
            window=2,
            min_ii=1,
            max_ii=2,
        )
        errors = verify_schedule(problem, 1, {"A": 0})
        self.assertTrue(any("操作集合" in e for e in errors))

    def test_verify_accepts_valid_schedule(self):
        problem = Problem(
            operations=(
                Operation("A", latency=1, reservations=(R("FU0", 0),)),
                Operation("B", latency=1, reservations=(R("FU1", 0),)),
            ),
            dependences=(Dependence("A", "B", distance=0),),
            window=3,
            min_ii=1,
            max_ii=2,
        )
        result = solve(problem)
        self.assertEqual(verify_schedule(problem, result.ii, result.start_times), [])


if __name__ == "__main__":
    unittest.main()
