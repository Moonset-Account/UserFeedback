"""布尔表达式 DAG 模型。

节点分三类：

* :class:`Leaf`：叶节点，绑定一个布尔变量，携带一次求值的非负整数成本；
* :class:`NotNode`：逻辑非，无短路、无随机选择，不计自身成本；
* :class:`Gate`：AND / OR 内部节点，可按给定概率 ``left_first_prob``
  决定先算左子式还是先算右子式；短路时跳过另一侧。

同一个节点对象可以在表达式中出现多次，以此显式表达“共享子式”：
节点以对象身份（构造时分配的唯一 ``uid``）去重，同一次请求内只在首次
被求值时产生叶节点成本，再次复用免费。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import count
from typing import Union

__all__ = [
    "AND",
    "OR",
    "Gate",
    "Leaf",
    "Node",
    "NotNode",
    "NOT",
    "collect_nodes",
    "collect_variables",
    "leaf_count",
    "gate_count",
]

_AND = "and"
_OR = "or"
_VALID_OPS = frozenset({_AND, _OR})

_uid_counter = count()


def _check_cost(cost: object) -> int:
    # bool 是 int 的子类，但 True/False 作为成本没有业务含义，显式拒绝。
    if isinstance(cost, bool) or not isinstance(cost, int):
        raise TypeError(f"叶节点成本必须是非负整数，收到: {cost!r}")
    if cost < 0:
        raise ValueError(f"叶节点成本必须非负，收到: {cost}")
    return cost


def _check_probability(prob: object) -> Fraction:
    if isinstance(prob, bool):
        raise TypeError(f"概率不能是布尔值，收到: {prob!r}")
    if isinstance(prob, Fraction):
        value = prob
    elif isinstance(prob, (int, str)):
        value = Fraction(prob)
    else:
        raise TypeError(
            "left_first_prob 必须是 Fraction、int 或可解析的分数字符串，"
            f"收到: {prob!r}"
        )
    if not 0 <= value <= 1:
        raise ValueError(f"left_first_prob 必须落在 [0, 1]，收到: {value}")
    return value


@dataclass(frozen=True)
class Leaf:
    """布尔变量叶节点。

    :param name: 变量名，必须是非空字符串。
    :param cost: 同一次请求中首次求值该叶节点的可见成本，非负整数。
    """

    name: str
    cost: int
    uid: int = field(default_factory=lambda: next(_uid_counter), compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("变量名必须是非空字符串")
        # dataclass(frozen=True) 下用 object.__setattr__ 完成校验后的归一化。
        object.__setattr__(self, "cost", _check_cost(self.cost))


@dataclass(frozen=True)
class NotNode:
    """逻辑非节点：先算子节点再取反，没有短路语义。"""

    operand: "Node"
    uid: int = field(default_factory=lambda: next(_uid_counter), compare=False)


@dataclass(frozen=True)
class Gate:
    """AND / OR 短路节点。

    :param op: ``"and"`` 或 ``"or"``。
    :param left: 左子节点。
    :param right: 右子节点。
    :param left_first_prob: 本次请求先算左子式的精确概率；
        先算右子式的概率为 ``1 - left_first_prob``。
    """

    op: str
    left: "Node"
    right: "Node"
    left_first_prob: Fraction = Fraction(1, 2)
    uid: int = field(default_factory=lambda: next(_uid_counter), compare=False)

    def __post_init__(self) -> None:
        if self.op not in _VALID_OPS:
            raise ValueError(f"op 必须是 {sorted(_VALID_OPS)} 之一，收到: {self.op!r}")
        if not isinstance(self.left, (Leaf, NotNode, Gate)):
            raise TypeError(f"左子节点必须是 Leaf/NotNode/Gate，收到: {self.left!r}")
        if not isinstance(self.right, (Leaf, NotNode, Gate)):
            raise TypeError(f"右子节点必须是 Leaf/NotNode/Gate，收到: {self.right!r}")
        object.__setattr__(self, "left_first_prob", _check_probability(self.left_first_prob))


Node = Union[Leaf, NotNode, Gate]


def AND(left: Node, right: Node, left_first_prob: object = Fraction(1, 2)) -> Gate:
    """构造 AND 短路节点。"""
    return Gate(op=_AND, left=left, right=right, left_first_prob=left_first_prob)


def OR(left: Node, right: Node, left_first_prob: object = Fraction(1, 2)) -> Gate:
    """构造 OR 短路节点。"""
    return Gate(op=_OR, left=left, right=right, left_first_prob=left_first_prob)


def NOT(operand: Node) -> NotNode:
    """构造逻辑非节点。"""
    if not isinstance(operand, (Leaf, NotNode, Gate)):
        raise TypeError(f"NOT 的操作数必须是 Leaf/NotNode/Gate，收到: {operand!r}")
    return NotNode(operand=operand)


def collect_nodes(root: Node) -> list[Node]:
    """返回从 ``root`` 可达的全部节点（按 DFS 先访问顺序、按 uid 去重）。

    若节点间出现环会抛出 :class:`ValueError`。
    """
    if not isinstance(root, (Leaf, NotNode, Gate)):
        raise TypeError(f"root 必须是 Leaf/NotNode/Gate，收到: {root!r}")

    # 三色标记的迭代式 DFS（0=未访问, 1=访问中, 2=完成），一次遍历同时
    # 完成去重收集与环检测。
    state: dict[int, int] = {}
    seen: dict[int, Node] = {}
    order: list[Node] = []
    stack: list[tuple[Node, bool]] = [(root, False)]

    while stack:
        node, entered = stack.pop()
        if not entered:
            status = state.get(node.uid, 0)
            if status == 2:
                continue
            if status == 1:
                raise ValueError("表达式中存在环，只支持无环 DAG")
            state[node.uid] = 1
            seen[node.uid] = node
            order.append(node)
            stack.append((node, True))
            if isinstance(node, Gate):
                stack.append((node.right, False))
                stack.append((node.left, False))
            elif isinstance(node, NotNode):
                stack.append((node.operand, False))
        else:
            state[node.uid] = 2

    return list(order)


def collect_variables(root: Node) -> frozenset[str]:
    """收集表达式中出现过的全部变量名。"""
    return frozenset(node.name for node in collect_nodes(root) if isinstance(node, Leaf))


def leaf_count(root: Node) -> int:
    """统计不同叶节点（按 uid 去重）的数量。"""
    return sum(1 for node in collect_nodes(root) if isinstance(node, Leaf))


def gate_count(root: Node) -> int:
    """统计不同 AND/OR 内部节点（按 uid 去重）的数量。"""
    return sum(1 for node in collect_nodes(root) if isinstance(node, Gate))
