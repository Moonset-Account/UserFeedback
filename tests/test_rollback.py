"""回退（应急版本组合、限定步数、离线切换）专项测试。"""

import unittest

from release_planner import NoSafePlanError, plan_release

from tests.helpers import (
    VERSION_NEW,
    VERSION_OLD,
    full_matrix,
    make_problem,
    make_replica,
    validate_result,
)

A, C = VERSION_OLD, VERSION_NEW


def _two_replica_problem(max_rollback_steps, edges_r0, edges_r1, emergency=(A, A)):
    replicas = [
        make_replica("r0", A, edges_r0),
        make_replica("r1", A, edges_r1),
    ]
    return make_problem(
        replicas,
        full_matrix((A, C)),
        target=(C, C),
        emergency=emergency,
        max_rollback_steps=max_rollback_steps,
        min_group_size=1,
    )


class RollbackLimitTest(unittest.TestCase):
    def test_plan_succeeds_when_every_state_within_rollback_budget(self):
        problem = _two_replica_problem(
            max_rollback_steps=2,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C), (C, A)],
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 2)
        distances = [step.rollback_distance for step in result.plan]
        self.assertEqual(distances, [0, 1, 2])

    def test_plan_fails_when_target_exceeds_rollback_budget(self):
        # 只允许 1 步回退：第一步后的 (C, A) 可一步回退，
        # 但目标 (C, C) 需要两步，规划必须拒绝
        problem = _two_replica_problem(
            max_rollback_steps=1,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C), (C, A)],
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

    def test_zero_budget_only_allows_emergency_equals_initial(self):
        problem = _two_replica_problem(
            max_rollback_steps=0,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C), (C, A)],
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

        # 应急组合就是初始组合时，0 步预算只允许零步计划
        zero_target = make_problem(
            [
                make_replica("r0", A, [(A, C), (C, A)]),
                make_replica("r1", A, [(A, C), (C, A)]),
            ],
            full_matrix((A, C)),
            target=(A, A),
            emergency=(A, A),
            max_rollback_steps=0,
            min_group_size=1,
        )
        result = plan_release(zero_target)
        self.assertEqual(result.length, 0)
        validate_result(self, zero_target, result)


class RollbackEdgesTest(unittest.TestCase):
    def test_rollback_uses_only_declared_directed_edges(self):
        # r1 没有 C->A 回退边：目标 (C, C) 永远无法退回应急组合
        problem = _two_replica_problem(
            max_rollback_steps=5,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C)],  # 只有升级边，没有回退边
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

        # 补上回退边后同样的目标即可规划
        fixed = _two_replica_problem(
            max_rollback_steps=5,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C), (C, A)],
        )
        result = plan_release(fixed)
        validate_result(self, fixed, result)
        self.assertEqual(result.plan[-1].versions, (C, C))

    def test_emergency_combo_need_not_equal_initial(self):
        # 应急组合是 (A, C)：r0 升到 C 后只需回退 r0 一步，
        # r1 保持 C 不动
        problem = _two_replica_problem(
            max_rollback_steps=1,
            edges_r0=[(A, C), (C, A)],
            edges_r1=[(A, C), (C, A)],
            emergency=(A, C),
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 2)
        # 目标 (C, C) 回退到 (A, C) 只需要一次切换
        final = result.plan[-1]
        self.assertEqual(final.rollback_distance, 1)
        self.assertEqual(len(final.rollback), 1)
        rb = final.rollback[0]
        self.assertEqual((rb.replica, rb.from_version, rb.to_version), (0, C, A))
        self.assertEqual(rb.offline_replicas, (0,))

    def test_rollback_path_itself_respects_offline_quorum(self):
        # 3 副本、quorum=2：回退路径上每次离线也必须留下可互通组。
        # 把 r2 的回退边拿掉后，目标无法回退，即使升级方向完全可行。
        edges_full = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges_full) for i in range(3)]
        problem = make_problem(
            replicas,
            full_matrix((A, C)),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=3,
            min_group_size=2,
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        # 每个回退步骤都必须带离线期间的可用组，且组规模 >= 2
        for step in result.plan:
            for rb in step.rollback:
                self.assertEqual(rb.offline_replicas, (rb.replica,))
                self.assertTrue(rb.available_groups)
                self.assertTrue(all(len(g) >= 2 for g in rb.available_groups))

        broken = make_problem(
            [
                make_replica("r0", A, edges_full),
                make_replica("r1", A, edges_full),
                make_replica("r2", A, [(A, C)]),  # 缺回退边
            ],
            full_matrix((A, C)),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=3,
            min_group_size=2,
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(broken)

    def test_rollback_distance_is_exact_shortest(self):
        # r0 有两跳回退链 C->B->A 和直达 C->A；应急为全 A。
        # 回退距离必须按直达边精确计算，而不是按两跳链高估。
        edges = [(A, C), (C, A), (C, "B"), ("B", A)]
        replicas = [
            make_replica("r0", A, edges),
            make_replica("r1", A, [(A, C), (C, A)]),
        ]
        problem = make_problem(
            replicas,
            full_matrix((A, "B", C)),
            target=(C, C),
            emergency=(A, A),
            max_rollback_steps=2,
            min_group_size=1,
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        # 目标 (C, C) 两个副本都可一步直达回退，最短距离 2
        self.assertEqual(result.plan[-1].rollback_distance, 2)
        self.assertEqual(
            [step.rollback_distance for step in result.plan],
            [0, 1, 2],
        )

        # 对照：去掉 r0 的直达回退边后，r0 需要两跳，目标回退距离变成 3，
        # 预算 2 不再放行
        chained = make_problem(
            [
                make_replica("r0", A, [(A, C), (C, "B"), ("B", A)]),
                make_replica("r1", A, [(A, C), (C, A)]),
            ],
            full_matrix((A, "B", C)),
            target=(C, C),
            emergency=(A, A),
            max_rollback_steps=2,
            min_group_size=1,
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(chained)


if __name__ == "__main__":
    unittest.main()
