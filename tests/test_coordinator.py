"""coordinator 模块测试：分片组装、冻结语义、原子提交与重点交错场景。"""

import unittest
from fractions import Fraction

from coordinator import (
    ProgressConstraint,
    Shard,
    StepResult,
    UpdateCoordinator,
    solve_step,
)
from coordinator.geometry import InfeasibleConstraints, project_halfspaces

F = Fraction


class HeadlineSequentialProjectionTests(unittest.TestCase):
    """题面重点：两个任务各自可满足，顺次投影却破坏前一个要求。

    任务 1（C1）: x + y >= 3
    任务 2（C2）: -2x - y >= 1
    基准更新取原点。
    """

    WEIGHTS = [[1, 1], [-2, -1]]
    BOUNDS = [3, 1]

    def test_each_projection_alone_is_feasible(self):
        p1 = project_halfspaces([0, 0], [self.WEIGHTS[0]],
                                 [self.BOUNDS[0]])
        p2 = project_halfspaces([0, 0], [self.WEIGHTS[1]],
                                 [self.BOUNDS[1]])
        self.assertEqual(p1, [F(3, 2), F(3, 2)])
        # C2 法向量 (-2,-1) 模方 5，投影 = (1/5)(-2,-1)。
        self.assertEqual(p2, [F(-2, 5), F(-1, 5)])
        self.assertGreaterEqual(p1[0] + p1[1], 3)
        self.assertGreaterEqual(-2 * p2[0] - p2[1], 1)

    def test_sequential_projection_breaks_first_requirement(self):
        # 先投到 C1，再把结果投到 C2：C1 不再成立。
        p1 = project_halfspaces([0, 0], [self.WEIGHTS[0]],
                                 [self.BOUNDS[0]])
        p2 = project_halfspaces(p1, [self.WEIGHTS[1]], [self.BOUNDS[1]])
        self.assertLess(p2[0] + p2[1], 3)
        self.assertEqual(p2[0] + p2[1], F(-3, 10))
        # 第二次投影本身满足 C2。
        self.assertGreaterEqual(-2 * p2[0] - p2[1], 1)

    def test_coordinator_solves_jointly_not_sequentially(self):
        # 同一任务版本，两个分片乱序（坐标 1 的分片先到）。
        shard_y = Shard(
            step_id=7,
            task_version=1,
            indices=[1],
            base_update=[0],
            frozen=[False],
            coord_caps=[None],
            constraints=(
                ProgressConstraint("t1", [1], 3, 1),
                ProgressConstraint("t2", [-1], 1, 1),
            ),
        )
        shard_x = Shard(
            step_id=7,
            task_version=1,
            indices=[0],
            base_update=[0],
            frozen=[False],
            coord_caps=[None],
            constraints=(
                ProgressConstraint("t1", [1], 3, 1),
                ProgressConstraint("t2", [-2], 1, 1),
            ),
        )
        coordinator = UpdateCoordinator(dimension=2)
        self.assertFalse(coordinator.is_complete())
        coordinator.receive(shard_y)
        self.assertEqual(coordinator.pending_coordinates, [0])
        with self.assertRaises(ValueError):
            coordinator.complete_step()  # 未集齐不能产出更新
        coordinator.receive(shard_x)
        self.assertTrue(coordinator.is_complete())

        result = coordinator.complete_step()
        self.assertIsInstance(result, StepResult)
        self.assertTrue(result.feasible)
        # 联合投影解 (-4, 7)，与顺次投影 (-7/10, 2/5) 完全不同。
        self.assertEqual(result.step_vector, [F(-4), F(7)])
        self.assertEqual(result.projection_distance_squared, F(65))
        self.assertEqual(result.step_id, 7)
        self.assertEqual(result.task_version, 1)
        self.assertEqual(result.shard_count, 2)
        active = set(result.active_constraints)
        self.assertEqual(active, {"task:t1", "task:t2"})


class FrozenCoordinateTests(unittest.TestCase):
    def test_frozen_coordinate_stays_zero_and_is_removed_from_solve(self):
        # 三维：坐标 1 冻结；任务 x0 + 2*x2 >= 4；基准 (1, 99, 0)。
        shard = Shard(
            step_id=1,
            task_version=3,
            indices=[0, 1, 2],
            base_update=[1, 99, 0],
            frozen=[False, True, False],
            coord_caps=[None, None, None],
            constraints=(ProgressConstraint("t", [1, 5, 2], 4, 3),),
        )
        result = solve_step([shard], dimension=3)
        self.assertTrue(result.feasible)
        self.assertEqual(result.step_vector[1], F(0))  # 冻结坐标恒为零
        # 自由空间 (x0, x2) 中投影到 x0 + 2 x2 >= 4：
        # 基准 (1,0)，法向 (1,2)，解 = (1,0) + (3/5)(1,2) = (8/5, 6/5)。
        self.assertEqual(result.step_vector[0], F(8, 5))
        self.assertEqual(result.step_vector[2], F(6, 5))
        self.assertEqual(result.projection_distance_squared, F(9, 5))
        # 约束分量中冻结坐标的权重 5 不参与计算。
        self.assertEqual(
            result.step_vector[0] + 2 * result.step_vector[2], F(4)
        )

    def test_all_coordinates_frozen_emits_zero(self):
        shard = Shard(
            step_id=2,
            task_version=1,
            indices=[0, 1],
            base_update=[3, -4],
            frozen=[True, True],
            coord_caps=[None, None],
        )
        result = solve_step([shard], dimension=2)
        self.assertTrue(result.feasible)
        self.assertEqual(result.step_vector, [F(0), F(0)])
        # 基准分量全部因冻结被丢弃，距离平方为 0。
        self.assertEqual(result.projection_distance_squared, F(0))


class CoordinateCapTests(unittest.TestCase):
    def test_per_coordinate_caps_clip_update(self):
        shard = Shard(
            step_id=3,
            task_version=1,
            indices=[0, 1],
            base_update=[5, -6],
            frozen=[False, False],
            coord_caps=[2, "3/2"],
        )
        result = solve_step([shard], dimension=2)
        self.assertTrue(result.feasible)
        self.assertEqual(result.step_vector, [F(2), F(-3, 2)])
        self.assertEqual(
            result.projection_distance_squared,
            (5 - 2) ** 2 + (-6 - F(-3, 2)) ** 2,
        )

    def test_zero_cap_pins_coordinate_without_marking_frozen(self):
        shard = Shard(
            step_id=4,
            task_version=1,
            indices=[0],
            base_update=[7],
            frozen=[False],
            coord_caps=[0],
        )
        result = solve_step([shard], dimension=1)
        self.assertTrue(result.feasible)
        self.assertEqual(result.step_vector, [F(0)])
        self.assertEqual(result.projection_distance_squared, F(49))


class InfeasibleAtomicFreezeTests(unittest.TestCase):
    def test_infeasible_step_freezes_whole_step(self):
        # 同一自由坐标 u0 上两个任务互相矛盾：u0 >= 2 且 -u0 >= 1。
        shard_a = Shard(
            step_id=9,
            task_version=4,
            indices=[0],
            base_update=[0],
            frozen=[False],
            coord_caps=[None],
            constraints=(
                ProgressConstraint("up", [1], 2, 4),
                ProgressConstraint("down", [-1], 1, 4),
            ),
        )
        # 第二个分片只提供坐标 1 的基准分量，不含约束。
        shard_b = Shard(
            step_id=9,
            task_version=4,
            indices=[1],
            base_update=[1],
            frozen=[False],
            coord_caps=[None],
        )
        result = solve_step([shard_b, shard_a], dimension=2)  # 乱序入参
        self.assertFalse(result.feasible)
        self.assertTrue(result.frozen_step)
        self.assertEqual(result.step_vector, [F(0), F(0)])
        self.assertEqual(result.active_constraints, [])
        # 冻结距离按未冻结基准 (0,1) 记录。
        self.assertEqual(result.projection_distance_squared, F(1))
        self.assertEqual(result.shard_count, 2)

    def test_cap_conflicting_with_progress_freezes_step(self):
        # u0 >= 5 但 |u0| <= 1，不可行。
        shard = Shard(
            step_id=5,
            task_version=1,
            indices=[0],
            base_update=[0],
            frozen=[False],
            coord_caps=[1],
            constraints=(ProgressConstraint("t", [1], 5, 1),),
        )
        result = solve_step([shard], dimension=1)
        self.assertFalse(result.feasible)
        self.assertEqual(result.step_vector, [F(0)])

    def test_infeasible_geometry_surfaces_directly(self):
        with self.assertRaises(InfeasibleConstraints):
            project_halfspaces([0], [[1], [-1]], [2, 1])


class AssemblyValidationTests(unittest.TestCase):
    def _shard(self, **overrides):
        params = dict(
            step_id=1,
            task_version=1,
            indices=[0],
            base_update=[0],
            frozen=[False],
            coord_caps=[None],
        )
        params.update(overrides)
        return Shard(**params)

    def test_step_id_mismatch_rejected(self):
        coordinator = UpdateCoordinator(dimension=2)
        coordinator.receive(self._shard(step_id=1, indices=[0]))
        with self.assertRaises(ValueError):
            coordinator.receive(self._shard(step_id=2, indices=[1]))

    def test_task_version_mismatch_rejected(self):
        coordinator = UpdateCoordinator(dimension=2)
        coordinator.receive(self._shard(task_version=1, indices=[0]))
        with self.assertRaises(ValueError):
            coordinator.receive(self._shard(task_version=2, indices=[1]))

    def test_duplicate_coordinate_rejected(self):
        coordinator = UpdateCoordinator(dimension=2)
        coordinator.receive(self._shard(indices=[0]))
        with self.assertRaises(ValueError):
            coordinator.receive(self._shard(indices=[0]))

    def test_out_of_range_index_rejected(self):
        coordinator = UpdateCoordinator(dimension=2)
        with self.assertRaises(ValueError):
            coordinator.receive(self._shard(indices=[2]))

    def test_negative_cap_rejected(self):
        with self.assertRaises(ValueError):
            self._shard(coord_caps=[-1])

    def test_length_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            self._shard(base_update=[1, 2])
        with self.assertRaises(ValueError):
            self._shard(frozen=[True, False])
        with self.assertRaises(ValueError):
            self._shard(coord_caps=[1, 2])

    def test_inconsistent_task_lower_bound_rejected(self):
        s1 = Shard(
            step_id=1, task_version=1, indices=[0], base_update=[0],
            frozen=[False], coord_caps=[None],
            constraints=(ProgressConstraint("t", [1], 3, 1),),
        )
        s2 = Shard(
            step_id=1, task_version=1, indices=[1], base_update=[0],
            frozen=[False], coord_caps=[None],
            constraints=(ProgressConstraint("t", [1], 4, 1),),
        )
        coordinator = UpdateCoordinator(dimension=2)
        coordinator.receive(s1)
        coordinator.receive(s2)
        with self.assertRaises(ValueError):
            coordinator.complete_step()

    def test_shard_task_version_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            Shard(
                step_id=1, task_version=1, indices=[0], base_update=[0],
                frozen=[False], coord_caps=[None],
                constraints=(ProgressConstraint("t", [1], 3, 2),),
            )


class SplitAndRationalTests(unittest.TestCase):
    def test_task_weights_split_across_shards_assemble(self):
        # 完整任务：(1/2) u0 - (1/3) u1 >= 1，基准 (0,0)，分两片乱序到达。
        s1 = Shard(
            step_id=11, task_version=5, indices=[1], base_update=[0],
            frozen=[False], coord_caps=[None],
            constraints=(ProgressConstraint("t", ["-1/3"], 1, 5),),
        )
        s0 = Shard(
            step_id=11, task_version=5, indices=[0], base_update=[0],
            frozen=[False], coord_caps=[None],
            constraints=(ProgressConstraint("t", ["1/2"], 1, 5),),
        )
        result = solve_step([s1, s0], dimension=2)
        self.assertTrue(result.feasible)
        # 投影 = b/(a.a) * a，a=(1/2,-1/3)，b=1；
        # a.a = 1/4 + 1/9 = 13/36 => 系数 36/13。
        self.assertEqual(result.step_vector, [F(18, 13), F(-12, 13)])
        self.assertEqual(
            result.projection_distance_squared, F(36, 13)
        )
        lhs = F(1, 2) * result.step_vector[0] - F(1, 3) * result.step_vector[1]
        self.assertEqual(lhs, F(1))

    def test_frozen_task_components_are_dropped(self):
        # 坐标 0 冻结；任务权重在坐标 0 上的分量必须被忽略。
        shard = Shard(
            step_id=12, task_version=1, indices=[0, 1],
            base_update=[10, 0], frozen=[True, False],
            coord_caps=[None, None],
            constraints=(ProgressConstraint("t", [9, 1], 2, 1),),
        )
        result = solve_step([shard], dimension=2)
        self.assertTrue(result.feasible)
        self.assertEqual(result.step_vector[0], F(0))
        self.assertEqual(result.step_vector[1], F(2))


if __name__ == "__main__":
    unittest.main()
