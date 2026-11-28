"""独立于规划器的极小化最大耗时暴力参考实现（测试辅助）。

与 ``dr_diag.planner`` 分开编写：不剪枝无区分力检查，直接枚举已解锁
检查的全部子集并按并行相容性过滤，仅按 minimax 定义递归，用于交叉
验证规划器输出的最坏耗时。
"""

from __future__ import annotations

from typing import FrozenSet, Optional

from dr_diag.model import Problem


def brute_force_worst_cost(
    problem: Problem, initial_done: Optional[FrozenSet[str]] = None
) -> float:
    """返回问题从 ``initial_done`` 状态起算的最优最坏耗时。"""

    checks = problem.checks
    initial_done = frozenset() if initial_done is None else frozenset(initial_done)

    def solve(candidates: FrozenSet[str], done: FrozenSet[str]) -> float:
        if len(candidates) == 1:
            return 0.0
        best: Optional[float] = None
        unlocked = [
            cid
            for cid in sorted(checks)
            if cid not in done and checks[cid].requires.issubset(done)
        ]
        for mask in range(1, 1 << len(unlocked)):
            batch = tuple(
                unlocked[i] for i in range(len(unlocked)) if mask & (1 << i)
            )
            members = frozenset(batch)
            if any(
                not members.issubset(checks[cid].parallel_with | {cid})
                for cid in batch
            ):
                continue
            groups = {}
            for scenario_id in candidates:
                key = tuple(
                    problem.result_of(scenario_id, cid) for cid in batch
                )
                groups.setdefault(key, set()).add(scenario_id)
            if len(groups) == 1:
                continue
            duration = max(checks[cid].duration for cid in batch)
            worst_child = max(
                solve(frozenset(group), done | members)
                for group in groups.values()
            )
            total = duration + worst_child
            best = total if best is None else min(best, total)
        return 0.0 if best is None else best

    return solve(problem.scenario_ids, initial_done)


def singleton_opener_cost(problem: Problem, check_id: str) -> float:
    """“根节点先单独做某条检查”这一固定策略的最坏耗时。"""

    sub_problem = Problem(
        scenario_ids=problem.scenario_ids,
        checks=problem.checks,
        results=problem.results,
    )
    groups = {}
    for scenario_id in problem.scenario_ids:
        key = (problem.result_of(scenario_id, check_id),)
        groups.setdefault(key, set()).add(scenario_id)
    worst_child = max(
        brute_force_worst_cost(
            Problem(
                scenario_ids=frozenset(group),
                checks=sub_problem.checks,
                results=sub_problem.results,
            ),
            initial_done=frozenset([check_id]),
        )
        for group in groups.values()
    )
    return problem.checks[check_id].duration + worst_child
