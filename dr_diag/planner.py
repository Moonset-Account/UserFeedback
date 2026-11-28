"""极小化最坏耗时的离线诊断决策规划器。

状态为 ``(剩余候选集合, 已完成检查集合)``。每一步从所有“已解锁、
尚未执行”的检查中枚举并行相容团（clique）作为候选检查批次；一批
并行检查按其中最长耗时计费。每个批次按三值结果向量（ok/bad/
unknown）把剩余候选分区，递归求解子状态，取所有结果分支的最坏值。
未知是独立观测，不会并入正常分区。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .model import Check, Problem, Result


@dataclass(frozen=True)
class Observation:
    """一条检查的可重放观测。"""

    check_id: str
    result: Result

    def to_dict(self) -> Dict[str, str]:
        return {"check_id": self.check_id, "result": self.result.value}


@dataclass(frozen=True)
class Step:
    """决策树中的一次检查批次。"""

    batch: Tuple[str, ...]
    duration: float
    is_parallel: bool

    def to_dict(self) -> Dict[str, object]:
        return {
            "batch": list(self.batch),
            "duration": self.duration,
            "is_parallel": self.is_parallel,
        }


# 分支键：与批次同序的观测元组（单检查批次长度为 1）。
BranchKey = Tuple[Observation, ...]


@dataclass
class DecisionNode:
    """决策树节点。

    三种叶子:

    * ``status == "identified"``：候选只剩一个故障组合；
    * ``status == "ambiguous"``：仍有多个候选，但已无检查能够区分
      （共存歧义，``ambiguous_candidates`` 给出无法区分的组合）；
    * 内部节点 ``status == "decision"``：含 ``step`` 与按结果向量
      索引的 ``children``。
    """

    status: str
    candidates: Tuple[str, ...]
    step: Optional[Step] = None
    children: Optional[Mapping[BranchKey, "DecisionNode"]] = None
    worst_remaining_cost: float = 0.0
    ambiguous_candidates: Tuple[str, ...] = ()

    @property
    def is_leaf(self) -> bool:
        return self.status in ("identified", "ambiguous")

    def to_dict(self) -> Dict[str, object]:
        """转成可 JSON 序列化的普通字典。"""

        payload: Dict[str, object] = {
            "status": self.status,
            "candidates": list(self.candidates),
            "worst_remaining_cost": self.worst_remaining_cost,
        }
        if self.step is not None:
            payload["step"] = self.step.to_dict()
        if self.children:
            payload["children"] = [
                {
                    "observations": [obs.to_dict() for obs in branch_key],
                    "child": child.to_dict(),
                }
                for branch_key, child in self.children.items()
            ]
        if self.ambiguous_candidates:
            payload["ambiguous_candidates"] = list(self.ambiguous_candidates)
        return payload


@dataclass
class _Planner:
    problem: Problem
    _cache: Dict[Tuple[FrozenSet[str], FrozenSet[str]], DecisionNode] = field(
        default_factory=dict
    )

    @property
    def checks(self) -> Mapping[str, Check]:
        return self.problem.checks

    def signature(
        self, candidates: FrozenSet[str], check_ids: Sequence[str]
    ) -> Dict[Tuple[Result, ...], FrozenSet[str]]:
        """按批次检查的结果向量给候选分组。

        结果向量按 ``check_ids`` 的固定顺序排列；``unknown`` 与
        ``ok``/``bad`` 一样是显式观测值，因此返回未知的检查会把
        “正常组合”与“依赖异常组合”分开，不会误判为正常。
        """

        groups: Dict[Tuple[Result, ...], List[str]] = {}
        ordered = tuple(check_ids)
        for scenario_id in sorted(candidates):
            key = tuple(
                self.problem.result_of(scenario_id, cid) for cid in ordered
            )
            groups.setdefault(key, []).append(scenario_id)
        return {key: frozenset(members) for key, members in groups.items()}

    def available_checks(
        self, candidates: FrozenSet[str], done: FrozenSet[str]
    ) -> List[str]:
        """已解锁且未执行、且对当前候选有区分力的检查。

        没有区分力的检查（所有剩余候选结果相同）即使执行也无法缩小
        候选集，直接排除，避免无意义的耗时与递归分支。
        """

        available: List[str] = []
        for cid, check in self.checks.items():
            if cid in done:
                continue
            if not check.requires.issubset(done):
                continue
            outcomes = {
                self.problem.result_of(scenario_id, cid)
                for scenario_id in candidates
            }
            if len(outcomes) > 1:
                available.append(cid)
        return sorted(available)

    def compatible_batches(self, available: Sequence[str]) -> List[Tuple[str, ...]]:
        """枚举可用检查的全部并行相容团（含单元素团）。

        一批检查必须两两出现在对方的 ``parallel_with`` 中。
        """

        cliques: set[Tuple[str, ...]] = set()
        for cid in available:
            cliques.add((cid,))
        grown = True
        while grown:
            grown = False
            for clique in list(cliques):
                members = frozenset(clique)
                for other in available:
                    if other in members:
                        continue
                    check = self.checks[other]
                    if members.issubset(check.parallel_with):
                        new_clique = tuple(sorted(members | {other}))
                        if new_clique not in cliques:
                            cliques.add(new_clique)
                            grown = True
        return sorted(cliques, key=lambda c: (len(c), c))

    def solve(
        self, candidates: FrozenSet[str], done: FrozenSet[str]
    ) -> DecisionNode:
        cache_key = (candidates, done)
        if cache_key in self._cache:
            return self._cache[cache_key]

        ordered_candidates = tuple(sorted(candidates))

        if len(candidates) == 1:
            node = DecisionNode(
                status="identified",
                candidates=ordered_candidates,
                worst_remaining_cost=0.0,
            )
            self._cache[cache_key] = node
            return node

        available = self.available_checks(candidates, done)
        if not available:
            # 仍有未执行检查时，它们必然全部无区分力；候选在所有检查
            # （含未解锁检查）上结果都相同，属于真正的共存歧义。
            node = DecisionNode(
                status="ambiguous",
                candidates=ordered_candidates,
                worst_remaining_cost=0.0,
                ambiguous_candidates=ordered_candidates,
            )
            self._cache[cache_key] = node
            return node

        best_node: Optional[DecisionNode] = None
        best_cost: Optional[float] = None

        for batch in self.compatible_batches(available):
            duration = max(self.checks[cid].duration for cid in batch)
            partitions = self.signature(candidates, batch)
            # 只产生单一分区的批次没有信息量，跳过（理论上已被
            # available_checks 的区分力过滤，这里再防御一次）。
            if len(partitions) == 1:
                continue

            child_done = done | frozenset(batch)
            children: Dict[BranchKey, DecisionNode] = {}
            worst_child_cost = 0.0
            for outcome_vector, subset in sorted(
                partitions.items(), key=lambda item: tuple(r.value for r in item[0])
            ):
                child = self.solve(subset, child_done)
                worst_child_cost = max(
                    worst_child_cost, child.worst_remaining_cost
                )
                branch_key = tuple(
                    Observation(check_id=cid, result=result)
                    for cid, result in zip(batch, outcome_vector)
                )
                children[branch_key] = child

            total = duration + worst_child_cost
            if (
                best_cost is None
                or total < best_cost
                or (total == best_cost and batch < best_node.step.batch)
            ):
                best_cost = total
                ordered_children = dict(
                    sorted(
                        children.items(),
                        key=lambda item: tuple(
                            (obs.check_id, obs.result.value) for obs in item[0]
                        ),
                    )
                )
                best_node = DecisionNode(
                    status="decision",
                    candidates=ordered_candidates,
                    step=Step(
                        batch=batch,
                        duration=duration,
                        is_parallel=len(batch) > 1,
                    ),
                    children=ordered_children,
                    worst_remaining_cost=total,
                )

        if best_node is None:
            # 所有可用检查都无法分区：共存歧义。
            node = DecisionNode(
                status="ambiguous",
                candidates=ordered_candidates,
                worst_remaining_cost=0.0,
                ambiguous_candidates=ordered_candidates,
            )
            self._cache[cache_key] = node
            return node

        self._cache[cache_key] = best_node
        return best_node


def plan(problem: Problem) -> DecisionNode:
    """对完整问题构建最优（最坏耗时最小）决策树。

    并列最优时确定性地选择批次 id 元组字典序最小的方案，保证重放
    与序列化结果稳定。
    """

    if not isinstance(problem, Problem):
        raise TypeError(f"期望 Problem，收到 {type(problem)!r}")
    planner = _Planner(problem=problem)
    return planner.solve(problem.scenario_ids, frozenset())
