"""发布前验收：比较同一公开结果下不同秘密赋值的可见成本分布。

规则真假（根节点布尔结果）属于可以对外公开的信息；本库要排查的是
*额外* 披露：在公开输入相同、公开结果也相同的前提下，如果不同秘密
赋值会让观察者看到不同的成本分布，求值耗时就泄露了隐私标记。

验收口径：

* 先按公开结果对候选秘密赋值分组，只在组内两两比较；
* 任一组内出现不同分布即判定 ``leaks=True``，并给出证据
  :class:`LeakageWitness`（两组赋值、同一公开结果、某个成本以及该成本
  在两组赋值下的确切概率与概率差）；
* 否则 ``leaks=False``，并报告本次覆盖到了哪些公开结果。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import product
from typing import Iterable, Mapping, Sequence

from .evaluation import Evaluation, evaluate
from .model import Node, collect_variables

__all__ = [
    "AcceptanceReport",
    "LeakageWitness",
    "accept",
    "secret_assignments_for",
]


@dataclass(frozen=True)
class LeakageWitness:
    """一次额外披露的确切证据。"""

    public_result: bool
    assignment_a: Mapping[str, bool]
    assignment_b: Mapping[str, bool]
    cost: int
    probability_a: Fraction
    probability_b: Fraction
    probability_difference: Fraction


@dataclass(frozen=True)
class AcceptanceReport:
    """验收结论。"""

    leaks: bool
    covered_public_results: frozenset[bool]
    groups: Mapping[bool, Sequence[Mapping[str, bool]]]
    witness: LeakageWitness | None
    evaluations: Mapping[str, Evaluation] = field(default_factory=dict)

    @property
    def accepted(self) -> bool:
        """``not leaks`` 的语义化别名。"""
        return not self.leaks


def secret_assignments_for(
    root: Node, secret_variables: Iterable[str]
) -> tuple[dict[str, bool], ...]:
    """枚举私密变量的全部真假组合（非私密变量取空，由公开输入补齐）。"""
    variables = tuple(secret_variables)
    if len(set(variables)) != len(variables):
        raise ValueError("secret_variables 中存在重复变量名")
    known = collect_variables(root)
    unknown = [name for name in variables if name not in known]
    if unknown:
        raise ValueError(f"以下私密变量不在表达式中: {sorted(unknown)}")
    return tuple(
        dict(zip(variables, values))
        for values in product((False, True), repeat=len(variables))
    )


def _merge_assignment(
    public_input: Mapping[str, bool], secret: Mapping[str, bool], root: Node
) -> dict[str, bool]:
    overlap = sorted(public_input.keys() & secret.keys())
    if overlap:
        raise ValueError(f"公开输入与秘密赋值不得包含同一变量: {overlap}")
    merged = dict(public_input)
    merged.update(secret)
    known = collect_variables(root)
    missing = sorted(known - merged.keys())
    if missing:
        raise ValueError(f"合并后的赋值仍缺少变量: {missing}")
    extra = sorted(merged.keys() - known)
    if extra:
        raise ValueError(f"出现表达式未使用的变量: {extra}")
    # 复用 evaluate 的布尔类型校验。
    return merged


def accept(
    root: Node,
    public_input: Mapping[str, bool],
    secret_assignments: Iterable[Mapping[str, bool]],
) -> AcceptanceReport:
    """执行发布前验收。

    :param root: 布尔表达式 DAG（允许共享子式）。
    :param public_input: 对所有候选秘密赋值保持一致的公开变量赋值。
    :param secret_assignments: 候选秘密赋值序列；必须覆盖表达式中所有
        未出现在 ``public_input`` 里的变量，且不得与公开输入变量重叠。
    """
    secrets = [dict(assignment) for assignment in secret_assignments]
    if not secrets:
        raise ValueError("至少需要一组候选秘密赋值")

    evaluations: dict[str, Evaluation] = {}
    groups: dict[bool, list[int]] = {}
    indexed_secrets: list[Mapping[str, bool]] = []

    for index, secret in enumerate(secrets):
        merged = _merge_assignment(public_input, secret, root)
        evaluation = evaluate(root, merged)
        evaluations[f"assignment_{index}"] = evaluation
        groups.setdefault(evaluation.result, []).append(index)
        indexed_secrets.append(secret)

    witness: LeakageWitness | None = None

    # 组内两两比较；不同公开结果之间不比较（结果真假本身允许公开）。
    for public_result in sorted(groups):
        member_indices = groups[public_result]
        for offset, i in enumerate(member_indices):
            for j in member_indices[offset + 1:]:
                eval_i = evaluations[f"assignment_{i}"]
                eval_j = evaluations[f"assignment_{j}"]
                dist_i = eval_i.distribution
                dist_j = eval_j.distribution
                costs = sorted(set(dist_i) | set(dist_j))
                for cost in costs:
                    prob_i = dist_i.get(cost, Fraction(0))
                    prob_j = dist_j.get(cost, Fraction(0))
                    difference = prob_i - prob_j
                    if difference != 0:
                        witness = LeakageWitness(
                            public_result=public_result,
                            assignment_a=dict(indexed_secrets[i]),
                            assignment_b=dict(indexed_secrets[j]),
                            cost=cost,
                            probability_a=prob_i,
                            probability_b=prob_j,
                            probability_difference=difference,
                        )
                        break
                if witness is not None:
                    break
            if witness is not None:
                break
        if witness is not None:
            break

    frozen_groups = {
        result: tuple(indexed_secrets[i] for i in indices)
        for result, indices in groups.items()
    }
    return AcceptanceReport(
        leaks=witness is not None,
        covered_public_results=frozenset(groups),
        groups=frozen_groups,
        witness=witness,
        evaluations=dict(evaluations),
    )
