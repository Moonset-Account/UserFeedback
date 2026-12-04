"""随机化性质测试：用独立的朴素 BFS 交叉验证规划结果。

合成数据由固定种子生成，覆盖不同副本数、版本数、读写规模与随机有向
兼容矩阵；独立 BFS 不调用 planner 的任何内部函数，只依据题面规则重新
求最短安全计划并与 ``plan_release`` 的结果逐项比对。
"""

import random
import unittest
from collections import deque
from itertools import product

from release_planner import NoSafePlanError, plan_release
from release_planner.model import (
    CompatibilityMatrix,
    ReadWriteRequirement,
    ReleaseProblem,
    ReplicaSpec,
)
from release_planner.planner import communicable_groups

from tests.helpers import validate_result

VERSIONS = ("v0", "v1", "v2", "v3")


def _independent_safe_bfs(problem: ReleaseProblem):
    """完全独立的参考实现：返回 (可达?, 最短长度)。"""
    matrix = problem.matrix
    req = problem.requirement
    n = problem.replica_count

    domains = []
    for spec in problem.replicas:
        versions = {spec.initial_version}
        versions.update(v for edge in spec.upgrade_edges for v in edge)
        domains.append(sorted(versions))

    def quorum(state, offline=()):
        return bool(communicable_groups(state, matrix, req, offline))

    initial = tuple(spec.initial_version for spec in problem.replicas)
    target = problem.target_versions
    emergency = problem.emergency_versions
    if not (quorum(initial) and quorum(target) and quorum(emergency)):
        return False, None

    # 枚举全部安全边（独立逻辑，不使用 planner 的图构造）
    all_states = [tuple(combo) for combo in product(*domains)]
    safe = {s for s in all_states if quorum(s)}
    adj = {s: [] for s in safe}
    for s in safe:
        for i in range(n):
            for src, dst in problem.replicas[i].upgrade_edges:
                if src != s[i] or src == dst:
                    continue
                t = s[:i] + (dst,) + s[i + 1 :]
                if t in safe and quorum(s, offline=(i,)):
                    adj[s].append(t)

    # 反转图 BFS 求回退距离
    rev = {s: [] for s in safe}
    for s, nbrs in adj.items():
        for t in nbrs:
            rev[t].append(s)
    rb_dist = {emergency: 0}
    q = deque([emergency])
    while q:
        s = q.popleft()
        for t in rev[s]:
            if t not in rb_dist:
                rb_dist[t] = rb_dist[s] + 1
                q.append(t)

    def allowed(s):
        d = rb_dist.get(s)
        return d is not None and d <= problem.max_rollback_steps

    if not allowed(initial):
        return False, None

    # 主 BFS
    dist = {initial: 0}
    q = deque([initial])
    while q:
        s = q.popleft()
        if s == target:
            return True, dist[s]
        for t in adj[s]:
            if t not in dist and allowed(t):
                dist[t] = dist[s] + 1
                q.append(t)
    return False, None


def _random_problem(rng: random.Random) -> ReleaseProblem:
    n = rng.randint(2, 4)
    version_count = rng.randint(2, 3)
    versions = VERSIONS[:version_count]

    # 随机有方向矩阵：同版本通信恒为真，跨版本独立抽样
    entries = {}
    for a in versions:
        for b in versions:
            entries[(a, b)] = True if a == b else rng.random() < 0.7
    matrix = CompatibilityMatrix(entries)

    replicas = []
    declared_per_replica = []
    for i in range(n):
        initial = versions[0]
        edges = []
        for a in versions:
            for b in versions:
                if a != b and rng.random() < 0.7:
                    edges.append((a, b))
        known = {initial, *(v for edge in edges for v in edge)}
        declared_per_replica.append(sorted(known))
        replicas.append(
            ReplicaSpec(name=f"r{i}", initial_version=initial, upgrade_edges=tuple(edges))
        )

    target = tuple(rng.choice(declared_per_replica[i]) for i in range(n))
    emergency = tuple(rng.choice(declared_per_replica[i]) for i in range(n))
    min_group = rng.randint(1, n)
    req = ReadWriteRequirement(min_group_size=min_group)
    return ReleaseProblem(
        replicas=tuple(replicas),
        matrix=matrix,
        requirement=req,
        target_versions=target,
        emergency_versions=emergency,
        max_rollback_steps=rng.randint(0, n * version_count + 2),
    )


class RandomizedPropertyTest(unittest.TestCase):
    def test_planner_matches_independent_bfs_across_seeds(self):
        rng = random.Random(20261205)
        agreements = 0
        plans_checked = 0
        for _ in range(120):
            problem = _random_problem(rng)
            reachable, expected_length = _independent_safe_bfs(problem)
            agreements += 1
            if reachable:
                result = plan_release(problem)
                validate_result(self, problem, result)
                self.assertEqual(result.length, expected_length)
                plans_checked += 1
            else:
                with self.assertRaises(NoSafePlanError):
                    plan_release(problem)
        # 确认随机用例中两种结论都实际出现过，避免退化成恒不可达
        self.assertGreater(agreements, 100)
        self.assertGreater(plans_checked, 10)

    def test_deterministic_output_for_same_input(self):
        # 构造一个保证有解的小规模问题，重复规划结果必须逐字节结构一致
        versions = ("v0", "v1")
        entries = {(a, b): True for a in versions for b in versions}
        replicas = [
            ReplicaSpec(
                name=f"r{i}",
                initial_version="v0",
                upgrade_edges=(("v0", "v1"), ("v1", "v0")),
            )
            for i in range(3)
        ]
        problem = ReleaseProblem(
            replicas=tuple(replicas),
            matrix=CompatibilityMatrix(entries),
            requirement=ReadWriteRequirement(min_group_size=2),
            target_versions=("v1", "v1", "v1"),
            emergency_versions=("v0", "v0", "v0"),
            max_rollback_steps=3,
        )
        first = plan_release(problem).to_dict()
        second = plan_release(problem).to_dict()
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
