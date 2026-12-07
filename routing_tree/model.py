"""路由决策树生成库的核心实现。

输入有限属性域、可行事件、每个事件对应的收件组标签以及有理权重，
生成一棵在可行事件上精确决定全部收件组、且期望取值成本最低的决策树。

成本模型：在一条根到叶子的路径上，每读取一个属性收取一次该属性的
读取成本（读过的值可被路径上后续判断复用，因此同一属性在一条路径上
至多被读取一次）。所有运算使用 :class:`fractions.Fraction` 精确有理数，
不使用浮点。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Sequence, Union

Rational = Union[int, Fraction, str]


class InfeasibleEventError(ValueError):
    """待路由事件的取值组合被可行事件模式排除（走到了不存在的分支）。"""


@dataclass(frozen=True)
class Leaf:
    """决策树叶子：到达此处时收件组已确定。

    :param label: 该叶子确定输出的收件组（任意可哈希标签，通常是 frozenset）。
    :param weighted_cost: 该子树的加权成本，叶子恒为 0。
    """

    label: Any
    weighted_cost: Fraction = Fraction(0)


@dataclass(frozen=True)
class Node:
    """决策树内部节点：读取 ``attribute`` 并按取值进入对应分支。

    :param attribute: 本节点读取的属性名。
    :param branches: 取值到子树的映射，按键在属性域中的顺序排列。
    :param attribute_cost: 读取该属性一次的成本（精确分数）。
    :param weighted_cost: 该子树的加权成本
        ``attribute_cost * 子树内事件权重和 + 各分支加权成本之和``。
    """

    attribute: str
    branches: Mapping[Any, "DecisionTree"]
    attribute_cost: Fraction
    weighted_cost: Fraction


DecisionTree = Union[Node, Leaf]


def _as_fraction(value: Rational, name: str) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TypeError(f"{name} 必须是 int、Fraction 或可解析的分数字符串，得到 {type(value)!r}")
    try:
        return Fraction(value)
    except (ZeroDivisionError, ValueError) as exc:
        raise ValueError(f"{name} 不是合法的有理数值: {value!r}") from exc


def _validate_inputs(
    domains: Mapping[str, Sequence[Any]],
    events: Sequence[Mapping[str, Any]],
    labels: Sequence[Any],
    weights: Sequence[Rational],
    costs: Mapping[str, Rational],
) -> tuple[list[dict[str, Any]], list[Fraction], dict[str, Fraction]]:
    if not isinstance(domains, Mapping):
        raise TypeError("domains 必须是属性名到取值序列的映射")
    if not domains:
        raise ValueError("至少需要一个属性")
    domain_values: dict[str, tuple[Any, ...]] = {}
    for attr, values in domains.items():
        if not isinstance(attr, str):
            raise TypeError("属性名必须是字符串")
        vals = tuple(values)
        if not vals:
            raise ValueError(f"属性 {attr!r} 的取值域不能为空")
        if len(set(vals)) != len(vals):
            raise ValueError(f"属性 {attr!r} 的取值域存在重复值")
        domain_values[attr] = vals

    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise TypeError("events 必须是事件映射的序列")
    if len(events) == 0:
        raise ValueError("至少需要一个可行事件")
    if len(labels) != len(events):
        raise ValueError(f"labels 长度 {len(labels)} 与 events 长度 {len(events)} 不一致")
    if len(weights) != len(events):
        raise ValueError(f"weights 长度 {len(weights)} 与 events 长度 {len(events)} 不一致")

    normalized_events: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, Any], ...]] = set()
    for index, event in enumerate(events):
        if not isinstance(event, Mapping):
            raise TypeError(f"事件 {index} 必须是属性到取值的映射")
        if set(event.keys()) != set(domain_values):
            raise ValueError(
                f"事件 {index} 的属性集合 {sorted(event.keys())} 与域属性 {sorted(domain_values)} 不一致"
            )
        assignment: dict[str, Any] = {}
        for attr, vals in domain_values.items():
            value = event[attr]
            try:
                hashable = value
                hash(hashable)
            except TypeError as exc:
                raise TypeError(f"事件 {index} 的属性 {attr!r} 取值不可哈希") from exc
            if value not in vals:
                raise ValueError(
                    f"事件 {index} 的属性 {attr!r} 取值 {value!r} 不在取值域 {list(vals)} 中"
                )
            assignment[attr] = value
        key = tuple((attr, assignment[attr]) for attr in domain_values)
        if key in seen:
            raise ValueError(f"事件 {index} 与更早的事件取值完全相同，可行事件不得重复")
        seen.add(key)
        normalized_events.append(assignment)

    for index, label in enumerate(labels):
        try:
            hash(label)
        except TypeError as exc:
            raise TypeError(f"标签 {index} 必须可哈希（收件组建议使用 frozenset）") from exc

    normalized_weights: list[Fraction] = []
    for index, raw in enumerate(weights):
        weight = _as_fraction(raw, f"weights[{index}]")
        if weight < 0:
            raise ValueError(f"weights[{index}] 不能为负，得到 {weight}")
        normalized_weights.append(weight)
    if sum(normalized_weights) <= 0:
        raise ValueError("事件权重总和必须为正数（允许个别零权重事件）")

    normalized_costs: dict[str, Fraction] = {}
    for attr in domain_values:
        cost = _as_fraction(costs.get(attr, 1), f"costs[{attr!r}]")
        if cost < 0:
            raise ValueError(f"属性 {attr!r} 的读取成本不能为负，得到 {cost}")
        normalized_costs[attr] = cost

    return normalized_events, normalized_weights, normalized_costs


def build_tree(
    domains: Mapping[str, Sequence[Any]],
    events: Sequence[Mapping[str, Any]],
    labels: Sequence[Any],
    weights: Sequence[Rational] | None = None,
    costs: Mapping[str, Rational] | None = None,
) -> DecisionTree:
    """生成期望取值成本最低的精确路由决策树。

    :param domains: 属性名到有限取值序列的映射，取值须可哈希且互不重复。
    :param events: 可行事件序列，每个事件是覆盖全部属性的完整赋值，
        取值必须落在对应域内，且事件之间不得完全重复。
    :param labels: 与 ``events`` 等长的收件组标签序列，标签须可哈希
        （多收件组场景使用 ``frozenset``）。
    :param weights: 与 ``events`` 等长的非负有理权重，允许零权重；
        权重总和必须严格为正。缺省全部为 1。
    :param costs: 属性到非负有理读取成本的映射，缺省成本为 1。
    :returns: :class:`Node` 或 :class:`Leaf`，每个节点携带精确的
        ``weighted_cost``（加权总成本，即期望成本乘以权重总和）。
    :raises ValueError: 输入不合法时抛出。
    """
    if weights is None:
        weights = [1] * len(events)
    if costs is None:
        costs = {}

    normalized_events, normalized_weights, normalized_costs = _validate_inputs(
        domains, events, labels, weights, costs
    )
    domain_order = list(domains.keys())
    weight_sums: dict[frozenset[int], Fraction] = {}

    def subset_weight(indices: frozenset[int]) -> Fraction:
        if indices not in weight_sums:
            weight_sums[indices] = sum((normalized_weights[i] for i in indices), Fraction(0))
        return weight_sums[indices]

    # 记忆化只按事件子集索引：同一子集无论沿哪条属性顺序到达，其最优子树
    # 都只依赖"还能读取哪些属性"。由于一条路径上每个属性至多读取一次，
    # 到达同一子集时已读取的属性集合必然相同（子集正是由这些属性的取值
    # 约束定义的），因此 (indices) 已足以唯一确定子问题。
    memo: dict[frozenset[int], DecisionTree] = {}

    def solve(indices: frozenset[int], used: frozenset[str]) -> DecisionTree:
        """返回子集 ``indices`` 的最优子树，``used`` 是路径上已读取的属性。

        递归定义：
          * 叶子可行 <=> 子集内**所有**事件（含零权重事件）的收件组标签一致；
            此时即使尚有属性未知也停止，叶子加权成本为 0。
          * 否则必须在尚未读取的属性中选一个读取并按取值分裂。读取成本
            = 单次成本 × 子集正权重和：纯零权重子集的正权重和为 0，因此
            仅为区分零权重事件而做的分裂不产生任何加权成本，也不会抬高
            正权重路径的期望成本，但分支照常建立，零权重事件沿自身取值
            下行并被精确路由。
          * 在所有合法分裂中取加权总成本最低者，同成本按属性名决胜，
            保证输出确定。不存在合法分裂时输入本身不可行，抛出 ValueError。
        """
        if indices in memo:
            return memo[indices]

        distinct_labels = {labels[i] for i in indices}
        if len(distinct_labels) == 1:
            tree: DecisionTree = Leaf(next(iter(distinct_labels)))
            memo[indices] = tree
            return tree

        total_weight = subset_weight(indices)  # 纯零权重子集时为 0
        best_tree: DecisionTree | None = None
        best_cost: Fraction | None = None

        for attr in domain_order:
            if attr in used:
                continue
            partition: dict[Any, list[int]] = {}
            for i in indices:
                partition.setdefault(normalized_events[i][attr], []).append(i)
            # 单值划分不提供任何信息，严格劣于（成本为 0 时等于）不划分，跳过。
            if len(partition) == 1:
                continue

            candidate_cost = normalized_costs[attr] * total_weight
            branches: dict[Any, DecisionTree] = {}
            for value in domains[attr]:
                if value not in partition:
                    continue
                child = solve(frozenset(partition[value]), used | {attr})
                candidate_cost += child.weighted_cost
                branches[value] = child

            # 同成本时按属性名决胜，保证输出确定。
            if best_cost is None or candidate_cost < best_cost or (
                candidate_cost == best_cost and attr < best_tree.attribute  # type: ignore[union-attr]
            ):
                best_cost = candidate_cost
                best_tree = Node(
                    attribute=attr,
                    branches=branches,
                    attribute_cost=normalized_costs[attr],
                    weighted_cost=candidate_cost,
                )

        if best_tree is None:
            raise ValueError(
                "无法区分收件组不同的事件：它们在全部剩余属性上的取值投影重合，"
                "不存在能精确路由的决策树"
            )

        memo[indices] = best_tree
        return best_tree

    return solve(frozenset(range(len(normalized_events))), frozenset())


def expected_cost(
    tree: DecisionTree,
    total_weight: Rational | None = None,
) -> Fraction:
    """返回决策树的期望取值成本。

    节点上记录的 ``weighted_cost`` 是**加权总成本**（每条根到叶子路径的
    读取成本按事件权重求和），期望成本还需除以权重总和。

    :param tree: :func:`build_tree` 返回的决策树。
    :param total_weight: 构造树时使用的事件权重总和，须为正数。
        提供时返回 ``weighted_cost / total_weight``（每单位权重的期望成本）；
        缺省时直接返回加权总成本。
    """
    if total_weight is None:
        return tree.weighted_cost
    denominator = _as_fraction(total_weight, "total_weight")
    if denominator <= 0:
        raise ValueError("total_weight 必须为正数")
    return tree.weighted_cost / denominator


def explain(tree: DecisionTree, event: Mapping[str, Any]) -> dict[str, Any]:
    """在树上路由一个事件并返回完整决策轨迹。

    :returns: 包含以下键的字典：
        ``label``：确定的收件组标签；
        ``cost``：本事件实际产生的读取成本（:class:`Fraction`）；
        ``read``：按读取顺序排列的属性名列表；
        ``path``：按读取顺序排列的 ``(属性, 取值, 该属性读取成本)`` 元组列表；
        ``leaf``：最终到达的 :class:`Leaf`。
    :raises KeyError: 树需要读取的属性在事件中缺失。
    :raises InfeasibleEventError: 取值组合被可行事件模式排除。
    """
    node = tree
    read: list[str] = []
    path: list[tuple[str, Any, Fraction]] = []
    total_cost = Fraction(0)

    while isinstance(node, Node):
        attr = node.attribute
        if attr not in event:
            raise KeyError(attr)
        value = event[attr]
        if value not in node.branches:
            raise InfeasibleEventError(
                f"属性 {attr!r} 的取值 {value!r} 在当前观测下没有可行分支，"
                f"可行取值为 {list(node.branches)}"
            )
        read.append(attr)
        path.append((attr, value, node.attribute_cost))
        total_cost += node.attribute_cost
        node = node.branches[value]

    return {
        "label": node.label,
        "cost": total_cost,
        "read": read,
        "path": path,
        "leaf": node,
    }


def route(tree: DecisionTree, event: Mapping[str, Any]) -> Any:
    """在树上路由一个事件，返回确定的收件组标签。"""
    return explain(tree, event)["label"]


def format_tree(tree: DecisionTree, indent: str = "  ") -> str:
    """将决策树渲染为可读的缩进文本，便于检查与文档化。"""

    lines: list[str] = []

    def render(node: DecisionTree, depth: int) -> None:
        prefix = indent * depth
        if isinstance(node, Leaf):
            lines.append(f"{prefix}-> 叶子 收件组={node.label!r} 加权成本={node.weighted_cost}")
            return
        lines.append(
            f"{prefix}读取 {node.attribute!r}（单次成本={node.attribute_cost}，"
            f"子树加权成本={node.weighted_cost}）"
        )
        for value, child in node.branches.items():
            lines.append(f"{prefix}{indent}若 {node.attribute} == {value!r}:")
            render(child, depth + 2)

    render(tree, 0)
    return "\n".join(lines)
