"""决策图节点与全局唯一表（hash-consing 工厂）。

节点结构是经典的 *reduced ordered binary decision diagram* 节点：

- 终端节点：``FALSE`` / ``TRUE`` 两个单例；
- 内部节点：保存变量名与低（变量取 0）、高（变量取 1）两个子节点。

两条归约规则在 :meth:`NodeFactory.make_node` 中强制生效：

1. **无效判断消去**：低、高子节点相同时该判断不起作用，直接返回子节点；
2. **相同子图合并**：同 ``(变量, 低, 高)`` 的节点只保留一份，多个根、
   多个 BDD 实例共享同一节点对象，因此“新旧公用节点只占一份内存”由
   对象同一性天然保证。

节点 :attr:`Node.node_id` 是工厂范围内的稳定整数编号，仅用于内存核算
与测试断言，不参与语义。
"""

from __future__ import annotations

from collections import deque
from typing import Mapping, Sequence, Union

__all__ = ["Node", "NodeFactory", "evaluate", "FALSE", "TRUE"]


class Node:
    """ROBDD 节点。

    内部节点通过 :meth:`NodeFactory.make_node` 创建；终端节点请直接使用
    工厂上的 ``FALSE`` / ``TRUE``。节点只读且按对象身份去重，请勿在外部
    修改字段。
    """

    __slots__ = ("node_id", "variable", "low", "high")

    def __init__(
        self,
        node_id: int,
        variable=None,
        low: "Node | None" = None,
        high: "Node | None" = None,
    ) -> None:
        self.node_id = node_id
        self.variable = variable
        self.low = low
        self.high = high

    @property
    def is_terminal(self) -> bool:
        """是否为终端节点。"""
        return self.variable is None

    @property
    def value(self) -> bool:
        """终端节点的布尔值；对内部节点访问会抛出异常。"""
        if self.variable is not None:
            raise ValueError("内部节点没有终端值")
        return self.node_id == 1  # FALSE=0, TRUE=1

    def __repr__(self) -> str:  # pragma: no cover - 仅便于调试
        if self.variable is None:
            return f"<terminal {'TRUE' if self.value else 'FALSE'} #{self.node_id}>"
        return (
            f"<node #{self.node_id} var={self.variable!r} "
            f"low=#{self.low.node_id} high=#{self.high.node_id}>"
        )


# 模块级便捷别名（真正的单例由 NodeFactory 在初始化时创建）。
FALSE: Node | None = None
TRUE: Node | None = None


class NodeFactory:
    """全局唯一表：管理终端单例与内部节点的 hash-consing。"""

    def __init__(self) -> None:
        # 终端节点固定占用 id 0 / 1。
        self._false = Node(0)
        self._true = Node(1)
        self._table: dict[tuple[object, Node, Node], Node] = {}
        self._all_nodes: list[Node] = [self._false, self._true]
        global FALSE, TRUE
        FALSE = self._false
        TRUE = self._true

    @property
    def FALSE(self) -> Node:
        return self._false

    @property
    def TRUE(self) -> Node:
        return self._true

    def make_node(self, variable, low: Node, high: Node) -> Node:
        """获取（或复用）一个内部节点。

        先应用无效判断消去（``low is high``），再查唯一表合并同构节点。
        """
        if not isinstance(low, Node) or not isinstance(high, Node):
            raise TypeError("子节点必须是 Node 实例")
        if variable is None:
            raise ValueError("内部节点必须携带变量名")

        # 归约规则 1：无效判断消去。
        if low is high:
            return low

        key = (variable, low, high)
        existing = self._table.get(key)
        if existing is not None:
            # 归约规则 2：相同子图合并。
            return existing

        node = Node(len(self._all_nodes), variable, low, high)
        self._table[key] = node
        self._all_nodes.append(node)
        return node

    def reachable(self, roots: Sequence[Node]) -> frozenset[Node]:
        """返回从给定根可达的全部节点（含两个终端）。"""
        seen: set[Node] = set()
        queue: deque[Node] = deque()
        for root in roots:
            if not isinstance(root, Node):
                raise TypeError("根必须是 Node 实例")
            if root not in seen:
                seen.add(root)
                queue.append(root)
        while queue:
            node = queue.popleft()
            if node.is_terminal:
                continue
            for child in (node.low, node.high):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
        return frozenset(seen)

    def node_count(self, roots: Sequence[Node]) -> int:
        """从给定根可达的不同节点数（含终端）。"""
        return len(self.reachable(roots))

    def snapshot(self) -> frozenset[Node]:
        """工厂当前已 intern 的全部节点，用于统计某次操作新建了哪些节点。"""
        return frozenset(self._all_nodes)

    def __len__(self) -> int:
        return len(self._all_nodes)


Assignment = Union[Mapping[str, object], Sequence[object]]


def _assignment_value(assignment: Assignment, variable, index: int) -> bool:
    if isinstance(assignment, Mapping):
        if variable not in assignment:
            raise KeyError(f"赋值缺少变量 {variable!r}")
        raw = assignment[variable]
    else:
        try:
            raw = assignment[index]
        except IndexError as exc:
            raise KeyError(f"赋值缺少位置 {index} 的变量 {variable!r}") from exc
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    raise ValueError(f"变量 {variable!r} 的取值必须是布尔值或 0/1，实际为 {raw!r}")


def evaluate(root: Node, assignment: Assignment, variables: Sequence[str]) -> bool:
    """按完整赋值求解决策图。

    ``variables`` 给出位置赋值（序列）时各变量的顺序；字典赋值可忽略该顺序，
    但仍会校验所有变量都有取值。
    """
    index_of = {name: i for i, name in enumerate(variables)}
    node = root
    while not node.is_terminal:
        if node.variable not in index_of:
            raise KeyError(f"节点变量 {node.variable!r} 不在变量列表中")
        take_high = _assignment_value(assignment, node.variable, index_of[node.variable])
        node = node.high if take_high else node.low
    return node.value
