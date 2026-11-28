"""决策树的可重放检查、候选缩小与分支枚举。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .model import Problem, Result
from .planner import BranchKey, DecisionNode, Observation


class ReplayError(ValueError):
    """重放观测与决策树分支不匹配时抛出。"""


@dataclass(frozen=True)
class Branch:
    """一条完整决策分支（从根到叶子的可重放路径）。

    属性:
        observations: 路径上按执行顺序记录的全部观测。
        terminal: 叶子节点。
        cumulative_cost: 路径上各批次耗时之和（该分支的实际耗时）。
    """

    observations: Tuple[Observation, ...]
    terminal: DecisionNode
    cumulative_cost: float

    @property
    def status(self) -> str:
        return self.terminal.status

    @property
    def remaining_candidates(self) -> Tuple[str, ...]:
        return self.terminal.candidates

    def to_dict(self) -> Dict[str, object]:
        return {
            "status": self.status,
            "observations": [obs.to_dict() for obs in self.observations],
            "remaining_candidates": list(self.remaining_candidates),
            "ambiguous_candidates": list(self.terminal.ambiguous_candidates),
            "cumulative_cost": self.cumulative_cost,
        }


def narrow_candidates(
    problem: Problem,
    observations: Mapping[str, "Result | str"],
    initial: Optional[Sequence[str]] = None,
) -> Tuple[str, ...]:
    """纯数据的候选缩小：与全部已知观测一致的故障组合。

    未知结果按字面值匹配——只与同样返回 ``unknown`` 的组合一致，
    不会被当成 ``ok``。``initial`` 可限定起始候选集合。
    """

    pool = frozenset(initial) if initial is not None else problem.scenario_ids
    normalized = {
        check_id: Result.coerce(value) for check_id, value in observations.items()
    }
    unknown_checks = [cid for cid in normalized if cid not in problem.checks]
    if unknown_checks:
        raise ReplayError(f"观测引用了不存在的检查: {sorted(unknown_checks)!r}")

    survivors: List[str] = []
    for scenario_id in sorted(pool):
        if all(
            problem.result_of(scenario_id, cid) == result
            for cid, result in normalized.items()
        ):
            survivors.append(scenario_id)
    return tuple(survivors)


def replay(
    root: DecisionNode,
    observations: Mapping[str, "Result | str"],
    allow_partial: bool = False,
) -> DecisionNode:
    """按观测重放决策树，返回落到的节点。

    观测按检查 id 给出；重放时要求每一批次的检查结果在映射中都能
    找到，且与树中的某个分支完全一致，否则抛 :class:`ReplayError`。

    ``allow_partial`` 为真时，允许观测只覆盖到某个内部节点：一旦
    下一批次的检查没有对应观测即停在当前节点（部分重放）。默认为
    假，要求观测足以走到叶子。
    """

    normalized = {
        check_id: Result.coerce(value) for check_id, value in observations.items()
    }
    node = root
    while not node.is_leaf:
        batch = node.step.batch
        missing = [cid for cid in batch if cid not in normalized]
        if missing:
            if allow_partial:
                return node
            raise ReplayError(
                f"重放在批次 {list(batch)!r} 处缺少检查观测: "
                f"{sorted(missing)!r}"
            )
        wanted: BranchKey = tuple(
            Observation(check_id=cid, result=normalized[cid]) for cid in batch
        )
        if wanted not in node.children:
            raise ReplayError(
                f"批次 {list(batch)!r} 的观测 "
                f"{[obs.to_dict() for obs in wanted]} 不匹配任何决策分支"
            )
        node = node.children[wanted]
    return node


def list_branches(root: DecisionNode) -> List[Branch]:
    """枚举决策树从根到每个叶子的全部可重放分支。"""

    branches: List[Branch] = []

    def walk(
        node: DecisionNode,
        observations: Tuple[Observation, ...],
        cumulative_cost: float,
    ) -> None:
        if node.is_leaf:
            branches.append(
                Branch(
                    observations=observations,
                    terminal=node,
                    cumulative_cost=cumulative_cost,
                )
            )
            return
        for branch_key, child in node.children.items():
            walk(
                child,
                observations + branch_key,
                cumulative_cost + node.step.duration,
            )

    walk(root, (), 0.0)
    return branches
