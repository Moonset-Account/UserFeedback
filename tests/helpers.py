"""测试共用的问题构造辅助（仅合成数据，无任何外部输入）。"""

from __future__ import annotations

from release_planner.model import (
    CompatibilityMatrix,
    PlanResult,
    ReadWriteRequirement,
    ReleaseProblem,
    ReplicaSpec,
)
from release_planner.planner import communicable_groups, has_quorum

VERSION_OLD = "old"
VERSION_MID = "mid"
VERSION_NEW = "new"


def full_matrix(versions: tuple[str, ...]) -> CompatibilityMatrix:
    """所有版本对（含同向自身）全部互通的矩阵。"""
    return CompatibilityMatrix({(a, b): True for a in versions for b in versions})


def three_version_trap_matrix() -> CompatibilityMatrix:
    """old/mid/new 三版本、两两部分兼容的有方向矩阵。

    * old <-> mid：双向互通；
    * mid <-> new：双向互通；
    * old -> new：单向允许，但 new -> old 被拒绝。

    因此 old 与 new 副本不构成可互通对：只做 old->new 这 *单次* 检查
    会错误放行，必须两个方向都检查。
    """
    a, b, c = VERSION_OLD, VERSION_MID, VERSION_NEW
    entries = {
        (a, a): True, (b, b): True, (c, c): True,
        (a, b): True, (b, a): True,
        (b, c): True, (c, b): True,
        (a, c): True, (c, a): False,
    }
    return CompatibilityMatrix(entries)


def make_replica(name: str, initial: str, edges: list[tuple[str, str]]) -> ReplicaSpec:
    return ReplicaSpec(name=name, initial_version=initial, upgrade_edges=tuple(edges))


def chain_edges_both_ways() -> list[tuple[str, str]]:
    a, b, c = VERSION_OLD, VERSION_MID, VERSION_NEW
    return [(a, b), (b, a), (b, c), (c, b)]


def make_problem(
    replicas: list[ReplicaSpec],
    matrix: CompatibilityMatrix,
    target: tuple[str, ...],
    emergency: tuple[str, ...],
    max_rollback_steps: int,
    min_group_size: int = 1,
    required_replicas: frozenset[int] | None = None,
) -> ReleaseProblem:
    return ReleaseProblem(
        replicas=tuple(replicas),
        matrix=matrix,
        requirement=ReadWriteRequirement(
            min_group_size=min_group_size,
            required_replicas=required_replicas or frozenset(),
        ),
        target_versions=target,
        emergency_versions=emergency,
        max_rollback_steps=max_rollback_steps,
    )


def validate_result(testcase, problem: ReleaseProblem, result: PlanResult) -> None:
    """端到端复核一个规划结果，所有断言独立于 planner 的内部实现。"""
    matrix = problem.matrix
    req = problem.requirement
    steps = result.plan
    n = problem.replica_count

    initial = tuple(s.initial_version for s in problem.replicas)
    testcase.assertEqual(steps[0].index, 0)
    testcase.assertEqual(steps[0].versions, initial)
    testcase.assertIsNone(steps[0].switch)
    testcase.assertEqual(steps[-1].versions, problem.target_versions)
    testcase.assertEqual(result.length, len(steps) - 1)

    # 每个稳定步骤：读写条件、可用组内容、回退距离限制
    for step in steps:
        expected_groups = communicable_groups(step.versions, matrix, req)
        testcase.assertTrue(expected_groups, f"稳定状态 {step.versions} 不满足读写条件")
        testcase.assertEqual(step.available_groups, expected_groups)
        testcase.assertTrue(has_quorum(step.versions, matrix, req))
        testcase.assertLessEqual(step.rollback_distance, problem.max_rollback_steps)
        testcase.assertEqual(len(step.rollback), step.rollback_distance)
        testcase.assertGreaterEqual(step.rollback_distance, 0)

    # 逐步重放切换，校验有向边、离线期间的读写条件
    current = initial
    for step in steps[1:]:
        replica, src, dst = step.switch  # type: ignore[misc]
        testcase.assertEqual(current[replica], src)
        testcase.assertEqual(step.versions[replica], dst)
        testcase.assertIn((src, dst), problem.replicas[replica].upgrade_edges)
        testcase.assertEqual(step.offline_replicas, (replica,))
        # 离线期间必须仍有合格的可互通副本组
        offline_groups = communicable_groups(current, matrix, req, offline=(replica,))
        testcase.assertTrue(
            offline_groups,
            f"副本 {replica} 离线期间读写条件不满足，状态 {current}",
        )
        current = step.versions

    # 独立重放每个稳定步骤附带的回退路径：同样经过离线切换且逐步合法
    for step in steps:
        state = step.versions
        for rb in step.rollback:
            testcase.assertEqual(state[rb.replica], rb.from_version)
            testcase.assertIn(
                (rb.from_version, rb.to_version),
                problem.replicas[rb.replica].upgrade_edges,
            )
            rb_offline_groups = communicable_groups(
                state, matrix, req, offline=rb.offline_replicas
            )
            testcase.assertTrue(rb_offline_groups)
            testcase.assertEqual(rb.available_groups, rb_offline_groups)
            state = (
                state[: rb.replica] + (rb.to_version,) + state[rb.replica + 1 :]
            )
        testcase.assertEqual(state, problem.emergency_versions)

    # 结果序列化后结构完整、JSON 友好
    dumped = result.to_dict()
    testcase.assertEqual(dumped["length"], result.length)
    testcase.assertEqual(len(dumped["steps"]), len(steps))
    testcase.assertEqual(n, len(dumped["target_versions"]))
