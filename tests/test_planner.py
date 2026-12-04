"""主规划测试：最短安全计划、交错升级、三版本部分兼容、离线安全。"""

import unittest

from release_planner import NoSafePlanError, plan_release
from release_planner.planner import communicable_groups

from tests.helpers import (
    VERSION_MID,
    VERSION_NEW,
    VERSION_OLD,
    chain_edges_both_ways,
    full_matrix,
    make_problem,
    make_replica,
    three_version_trap_matrix,
    validate_result,
)

A, B, C = VERSION_OLD, VERSION_MID, VERSION_NEW


class BasicPlanningTest(unittest.TestCase):
    def _rolling_problem(self, min_group_size):
        edges = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges) for i in range(3)]
        return make_problem(
            replicas,
            full_matrix((A, C)),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=3,
            min_group_size=min_group_size,
        )

    def test_rolling_upgrade_quorum_two_is_three_switches(self):
        problem = self._rolling_problem(min_group_size=2)
        result = plan_release(problem)
        validate_result(self, problem, result)
        # 三个副本各切换一次，BFS 给出长度 3 的最短计划
        self.assertEqual(result.length, 3)
        order = [step.switch[0] for step in result.plan[1:]]
        self.assertEqual(sorted(order), [0, 1, 2])
        # 每一步离线期间都恰好保留一个规模 2 的可互通组
        for step in result.plan[1:]:
            offline_groups = communicable_groups(
                result.plan[step.index - 1].versions,
                problem.matrix,
                problem.requirement,
                offline=(step.switch[0],),
            )
            self.assertTrue(offline_groups)

    def test_quorum_three_means_no_offline_switch_possible(self):
        problem = self._rolling_problem(min_group_size=3)
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

    def test_initial_equals_target_is_zero_step_plan(self):
        edges = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges) for i in range(3)]
        problem = make_problem(
            replicas,
            full_matrix((A, C)),
            target=(A, A, A),
            emergency=(A, A, A),
            max_rollback_steps=0,
            min_group_size=2,
        )
        result = plan_release(problem)
        self.assertEqual(result.length, 0)
        validate_result(self, problem, result)
        self.assertEqual(result.plan[0].rollback_distance, 0)
        self.assertEqual(result.plan[0].rollback, ())


class ShortestPathTest(unittest.TestCase):
    def test_direct_edge_preferred_over_two_hop_chain(self):
        # r0 既有直达边 A->C，也有经过 B 的两跳链；最短计划必须走直达边
        r0 = make_replica("r0", A, [(A, B), (B, A), (B, C), (C, B), (A, C), (C, A)])
        r1 = make_replica("r1", A, [(A, C), (C, A)])
        problem = make_problem(
            [r0, r1],
            full_matrix((A, B, C)),
            target=(C, C),
            emergency=(A, A),
            max_rollback_steps=4,
            min_group_size=1,
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 2)
        r0_step = next(step for step in result.plan if step.switch and step.switch[0] == 0)
        self.assertEqual(r0_step.switch, (0, A, C))  # 直达，而不是 A->B->C

    def test_interleaved_upgrade_of_two_replica_classes(self):
        # 两组副本交错升级：r0/r1 走 A->C，r2 必须经 B 过渡；验证计划可以
        # 交错推进而不是僵化地整组切换
        direct = [(A, C), (C, A)]
        via_mid = chain_edges_both_ways()
        replicas = [
            make_replica("r0", A, direct),
            make_replica("r1", A, direct),
            make_replica("r2", A, via_mid),
        ]
        problem = make_problem(
            replicas,
            full_matrix((A, B, C)),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=4,
            min_group_size=2,
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        # r0/r1 各 1 跳、r2 两跳，最短共 4 次切换
        self.assertEqual(result.length, 4)
        versions_seen = [step.versions for step in result.plan]
        # 至少存在一个不同副本类正在“更换中交错”的稳定状态：
        # 即有副本已到 C、同时 r2 停在过渡版本 B
        self.assertTrue(
            any(C in state and state[2] == B for state in versions_seen),
            f"计划中缺少交错状态，实际状态序列：{versions_seen}",
        )
        # 最终状态正确
        self.assertEqual(versions_seen[-1], (C, C, C))


class ThreeVersionTrapTest(unittest.TestCase):
    """三个版本两两部分兼容时，不能仅凭新旧版本的单次检查放行。"""

    def _trap_problem(self, n, min_group_size, max_rollback_steps, direct_only=()):
        # direct_only 中的副本只给 A->C 直达边（含反向），其余副本同时拥有
        # 过渡链 A->B->C 与直达边；所有边都带反向声明以便回退
        replicas = []
        for i in range(n):
            if i in direct_only:
                edges = [(A, C), (C, A)]
            else:
                edges = chain_edges_both_ways() + [(A, C), (C, A)]
            replicas.append(make_replica(f"r{i}", A, edges))
        return make_problem(
            replicas,
            three_version_trap_matrix(),
            target=(C,) * n,
            emergency=(A,) * n,
            max_rollback_steps=max_rollback_steps,
            min_group_size=min_group_size,
        )

    def test_partial_compatibility_forces_safe_mixing_pattern(self):
        # old->new 单向允许、new->old 拒绝：old/new 副本不能同组。
        # quorum=2、3 副本时，任何稳定状态都必须保留两个同版本副本成组。
        # 直达边存在时的最短安全计划是 4 次切换：先两个 A->C（CCA），
        # 再把剩下的两个 A 经离线窗口换上来（CCC）——规划器必须逐对做
        # 双向检查，单次 old->new 放行不足以让 A/C 混合状态通过。
        problem = self._trap_problem(n=3, min_group_size=2, max_rollback_steps=6)
        result = plan_release(problem)
        validate_result(self, problem, result)

        self.assertEqual(result.length, 4)
        states = [step.versions for step in result.plan]
        self.assertEqual(states[0], (A, A, A))
        self.assertEqual(states[-1], (C, C, C))
        # 中途必然出现 old/new 混合状态；混合状态中任何合格组都绝不能
        # 同时包含 old 与 new 副本（它们双向不互通），过渡版本 B 可作为桥
        mixed = [s for s in states if A in s and C in s]
        self.assertTrue(mixed, "计划应当覆盖 old/new 混合的稳定状态")
        for state in mixed:
            groups = communicable_groups(state, problem.matrix, problem.requirement)
            self.assertTrue(groups)
            for group in groups:
                has_old = any(state[i] == A for i in group)
                has_new = any(state[i] == C for i in group)
                self.assertFalse(
                    has_old and has_new,
                    f"混合状态 {state} 出现了跨 old/new 的可互通组 {group}",
                )

    def test_transitional_version_path_is_safe_but_longer(self):
        # 只保留过渡链（撤掉直达边）时，规划仍可完成，最短计划长度为 6，
        # 全程不出现 A/C 直接混合，且必须经过过渡版本 B
        replicas = [
            make_replica(f"r{i}", A, chain_edges_both_ways()) for i in range(3)
        ]
        problem = make_problem(
            replicas,
            three_version_trap_matrix(),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=6,
            min_group_size=2,
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 6)
        states = [step.versions for step in result.plan]
        # old 与 new 即使在同一状态共存，也绝不能落进同一个可互通组
        for state in states:
            for group in communicable_groups(state, problem.matrix, problem.requirement):
                has_old = any(state[i] == A for i in group)
                has_new = any(state[i] == C for i in group)
                self.assertFalse(has_old and has_new)
        # 过渡版本 B 必然被用到
        self.assertTrue(any(B in state for state in states))
        # 每次切换都严格沿 A->B->C 或其反向边，没有跳跃
        for step in result.plan[1:]:
            replica, src, dst = step.switch
            self.assertIn((src, dst), chain_edges_both_ways())

    def test_partial_compatibility_negative_no_safe_plan(self):
        # r0 只有过渡链，r1/r2/r3 只有 A->C 直达边；quorum=3。
        # 任何直达切换都会让 A、C 共存且组不出规模 3 的双向连通团，
        # 而 r1-r3 没有过渡边，整体无解。
        problem = self._trap_problem(
            n=4, min_group_size=3, max_rollback_steps=8, direct_only={1, 2, 3}
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

    def test_directed_matrix_blocks_unsafe_first_switch(self):
        # 独立断言部分兼容矩阵的判定细节：
        # old->new 单次检查为真，但双向检查失败，old/new 不构成可互通对。
        problem = self._trap_problem(n=3, min_group_size=2, max_rollback_steps=6)
        self.assertTrue(problem.matrix.allows(A, C))
        self.assertFalse(problem.matrix.allows(C, A))

        # r0 直达 A->C 后，(C, A, A) 里 C 是孤立点：没有任何包含 r0 的
        # 规模 2 可互通组（只有两个 A 自己成组）
        groups = communicable_groups((C, A, A), problem.matrix, problem.requirement)
        self.assertEqual(groups, ((1, 2),))
        # 对照：A->B 过渡后的 (B, A, A) 中 B 与两个 A 都互通
        self.assertEqual(
            communicable_groups((B, A, A), problem.matrix, problem.requirement),
            ((0, 1, 2),),
        )
        # 规划器因此选择过渡边而不是直达边作为第一步
        result = plan_release(problem)
        self.assertEqual(result.plan[1].switch, (0, A, B))

    def test_naive_single_direction_check_would_admit_unsafe_mix(self):
        # 若实现只检查 old->new 单方向，(C, A, A) 会被误判为存在
        # 包含 r0 的规模 2 组；正确实现必须两个方向都检查
        problem = self._trap_problem(n=3, min_group_size=2, max_rollback_steps=6)
        groups = communicable_groups((C, A, A), problem.matrix, problem.requirement)
        for group in groups:
            if 0 in group:
                self.fail(f"包含 new 副本 r0 的组不应被放行，得到 {group}")


class RequiredReplicaTest(unittest.TestCase):
    def test_required_replica_offline_always_breaks_quorum(self):
        # 必含副本一旦离线，离线期间就不存在合格组，因此任何需要它
        # 离线的切换都必须被禁止：非平凡发布无解
        edges = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges) for i in range(4)]
        problem = make_problem(
            replicas,
            full_matrix((A, C)),
            target=(C, C, C, C),
            emergency=(A, A, A, A),
            max_rollback_steps=4,
            min_group_size=2,
            required_replicas=frozenset({0}),
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)

    def test_zero_step_plan_with_required_replica_is_allowed(self):
        # 目标等于初始时无需任何离线切换，必含副本规则可以正常满足
        edges = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges) for i in range(2)]
        problem = make_problem(
            replicas,
            full_matrix((A, C)),
            target=(A, A),
            emergency=(A, A),
            max_rollback_steps=0,
            min_group_size=1,
            required_replicas=frozenset({0}),
        )
        result = plan_release(problem)
        validate_result(self, problem, result)
        self.assertEqual(result.length, 0)
        self.assertTrue(any(0 in g for g in result.plan[0].available_groups))

    def test_required_replica_makes_plan_impossible_with_quorum_three(self):
        edges = [(A, C), (C, A)]
        replicas = [make_replica(f"r{i}", A, edges) for i in range(3)]
        problem = make_problem(
            replicas,
            full_matrix((A, C)),
            target=(C, C, C),
            emergency=(A, A, A),
            max_rollback_steps=3,
            min_group_size=3,
            required_replicas=frozenset({0}),
        )
        with self.assertRaises(NoSafePlanError):
            plan_release(problem)


if __name__ == "__main__":
    unittest.main()
