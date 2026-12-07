"""布尔求值与可见成本分布的精确计算。

成本模型（与题面一致）：

1. 叶节点成本由输入给定；同一次请求内，同一节点（按节点 ``uid``）首次
   被求值时计入成本，之后因共享子式复用而免费。
2. AND / OR 节点可以按 ``left_first_prob`` 的概率先算左子式，否则先算
   右子式；短路成立时跳过另一侧，被跳过的子树不产生任何成本。
3. NOT 节点先算子节点再取反，不短路、不随机、自身无成本。
4. 内部节点本身不携带成本，可见成本只来自被实际求值的叶节点。

分布是精确的：枚举每个短路节点在一次请求中的左右选择（共 ``2^g`` 种
执行计划，``g`` 为不同短路节点数），用 :class:`fractions.Fraction` 计算
每种计划的概率，再按该计划实际产生的总成本聚合，全程不使用浮点。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from typing import Mapping

from .model import Gate, Leaf, Node, NotNode, collect_nodes

__all__ = ["Evaluation", "evaluate", "cost_distribution"]


def _check_assignment(root: Node, assignment: Mapping[str, bool]) -> dict[str, bool]:
    if not isinstance(assignment, Mapping):
        raise TypeError(f"变量赋值必须是映射类型，收到: {type(assignment).__name__}")
    normalized: dict[str, bool] = {}
    for key, value in assignment.items():
        if not isinstance(key, str):
            raise TypeError(f"变量名必须是字符串，收到: {key!r}")
        if not isinstance(value, bool):
            raise TypeError(f"变量 {key!r} 的值必须是布尔值，收到: {value!r}")
        normalized[key] = value
    missing = sorted({node.name for node in collect_nodes(root) if isinstance(node, Leaf)}
                     - normalized.keys())
    if missing:
        raise ValueError(f"变量赋值缺少以下变量: {missing}")
    return normalized


def _plan_probability(gates: list[Gate], left_first_flags: tuple[bool, ...]) -> Fraction:
    weight = Fraction(1)
    for gate, left_first in zip(gates, left_first_flags):
        weight *= gate.left_first_prob if left_first else (1 - gate.left_first_prob)
    return weight


def _run_plan(
    root: Node,
    assignment: Mapping[str, bool],
    left_first_choice: Mapping[int, bool],
) -> tuple[bool, int]:
    """按固定的左右选择计划执行一次求值，返回 (结果, 总成本)。"""
    values: dict[int, bool] = {}
    charged: set[int] = set()
    total_cost = 0

    def value_of(node: Node) -> bool:
        if node.uid in values:  # 共享子式：同一次请求复用，结果与成本都只算一次
            return values[node.uid]

        if isinstance(node, Leaf):
            nonlocal total_cost
            if node.uid not in charged:
                charged.add(node.uid)
                total_cost += node.cost
            result = assignment[node.name]
        elif isinstance(node, NotNode):
            result = not value_of(node.operand)
        else:
            assert isinstance(node, Gate)
            first, second = (
                (node.left, node.right)
                if left_first_choice[node.uid]
                else (node.right, node.left)
            )
            first_value = value_of(first)
            if node.op == "and":
                short_circuit = not first_value
            else:
                short_circuit = first_value
            if short_circuit:
                result = first_value  # AND 遇 False、OR 遇 True，短路值即结果
            else:
                second_value = value_of(second)
                result = first_value and second_value if node.op == "and" \
                    else first_value or second_value

        values[node.uid] = result
        return result

    return value_of(root), total_cost


@dataclass(frozen=True)
class Evaluation:
    """一次分布计算的完整结果。

    :param result: 根节点在该赋值下的公开布尔结果。
    :param distribution: 成本 -> 精确概率（Fraction）的映射，
        只包含概率非零的成本，概率之和恒为 1。
    :param expected_cost: 期望成本，精确 Fraction。
    :param support: 可能出现的全部成本，升序排列。
    """

    result: bool
    distribution: Mapping[int, Fraction]
    expected_cost: Fraction
    support: tuple[int, ...]


def evaluate(root: Node, assignment: Mapping[str, bool]) -> Evaluation:
    """计算 ``root`` 在给定完整变量赋值下的公开结果与可见成本分布。"""
    normalized = _check_assignment(root, assignment)
    nodes = collect_nodes(root)
    gates = [node for node in nodes if isinstance(node, Gate)]

    distribution: dict[int, Fraction] = {}
    result: bool | None = None

    # 每个短路节点独立选择一次左先/右先；概率为 0 的计划仍会枚举，
    # 但聚合权重为 0，不影响精确结果，同时保证边界概率 p=0/1 可直接处理。
    for left_first_flags in product((True, False), repeat=len(gates)):
        weight = _plan_probability(gates, left_first_flags)
        if weight == 0:
            continue
        choice = {gate.uid: flag for gate, flag in zip(gates, left_first_flags)}
        plan_result, cost = _run_plan(root, normalized, choice)
        distribution[cost] = distribution.get(cost, Fraction(0)) + weight
        if result is None:
            result = plan_result
        elif result != plan_result:  # 同一赋值下布尔结果不可能随计划变化
            raise AssertionError("内部错误：同一赋值出现不同求值结果")

    if result is None:  # 没有短路节点时 product 仍会产生一个全空组合
        raise AssertionError("内部错误：未产生任何求值计划")

    expected = sum((cost * prob for cost, prob in distribution.items()), Fraction(0))
    support = tuple(sorted(distribution))
    return Evaluation(
        result=result,
        distribution=dict(sorted(distribution.items())),
        expected_cost=expected,
        support=support,
    )


def cost_distribution(
    root: Node, assignment: Mapping[str, bool]
) -> Mapping[int, Fraction]:
    """只取成本 -> 精确概率的分布。"""
    return evaluate(root, assignment).distribution
