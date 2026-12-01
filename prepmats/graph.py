"""运算图: 公开分支、私密选择、交汇点与私密乘法节点。

节点类型
========
* ``Mul``             私密乘法, 每个活跃实例消耗一份一次性材料。
* ``PublicBranch``    公开条件分支, 只执行 ``selected`` 指定的一侧
                      (未选中一侧的任何节点都不占材)。
* ``PrivateSelect``   私密选择, 选择本身不公开, 两侧均可能执行,
                      因此两侧的乘法都必须预留材料。
* ``Join``            分支交汇点, 本身不占材, 仅用于表达控制流汇聚。

活跃乘法实例的判定
==================
``Graph.active_instances()`` 按确定性的后序拓扑顺序返回当前轨迹下
真正会执行的 ``Mul`` 实例:

* 普通路径上的 Mul 始终活跃;
* PublicBranch 仅递归选中侧;
* PrivateSelect 两侧都递归;
* 同一 Mul 节点即使被下游多次引用, 输出列表中也只出现一次
  (消费一次的语义在分配阶段按实例编号保证)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from prepmats.exceptions import GraphError, UnknownInstanceError


class Node:
    """节点基类, 携带实例编号与直接前驱。"""

    def __init__(self, instance_id: str, preds: Optional[Sequence["Node"]] = None):
        self.instance_id = instance_id
        self.preds: List[Node] = list(preds) if preds else []

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"{type(self).__name__}({self.instance_id!r})"


class Mul(Node):
    """私密乘法节点。内容描述 (operands) 仅用于说明, 不参与去重。"""

    def __init__(
        self,
        instance_id: str,
        preds: Optional[Sequence[Node]] = None,
        *,
        operands: Optional[tuple] = None,
    ):
        super().__init__(instance_id, preds)
        # 两个内容相同、实例编号不同的 Mul 可以拥有相同 operands,
        # 模块必须仍然把它们视为两个独立实例, 分配不同材料。
        self.operands = operands


class PublicBranch(Node):
    """公开分支: 只有 ``selected`` 一侧进入执行轨迹。"""

    def __init__(
        self,
        instance_id: str,
        left: Node,
        right: Node,
        selected: str,
        preds: Optional[Sequence[Node]] = None,
    ):
        super().__init__(instance_id, preds)
        if selected not in ("left", "right"):
            raise GraphError(
                f"PublicBranch {instance_id!r} 的 selected 必须是 'left'/'right'"
            )
        self.left = left
        self.right = right
        self.selected = selected


class PrivateSelect(Node):
    """私密选择: 两侧均可能执行, 两侧乘法都要占材。"""

    def __init__(
        self,
        instance_id: str,
        left: Node,
        right: Node,
        preds: Optional[Sequence[Node]] = None,
    ):
        super().__init__(instance_id, preds)
        self.left = left
        self.right = right


class Join(Node):
    """分支交汇点: 控制流汇聚, 本身不消耗材料。"""

    def __init__(self, instance_id: str, preds: Optional[Sequence[Node]] = None):
        super().__init__(instance_id, preds)


@dataclass
class Graph:
    """整张运算图。``roots`` 给出入口节点 (可为多个)。"""

    roots: List[Node] = field(default_factory=list)

    # ------------------------------------------------------------------
    # 结构校验
    # ------------------------------------------------------------------
    def all_nodes(self) -> List[Node]:
        """确定性后序遍历返回全部节点 (含未被公开分支选中的节点)。"""
        seen: dict[str, Node] = {}
        order: List[Node] = []

        def visit(node: Node, stack: frozenset[str]) -> None:
            if node.instance_id in stack:
                raise GraphError(f"运算图存在环, 节点 {node.instance_id!r}")
            if node.instance_id in seen:
                if seen[node.instance_id] is not node:
                    raise GraphError(
                        f"实例编号 {node.instance_id!r} 被两个不同节点复用"
                    )
                return
            next_stack = stack | {node.instance_id}
            for pred in node.preds:
                visit(pred, next_stack)
            if isinstance(node, PublicBranch):
                visit(node.left, next_stack)
                visit(node.right, next_stack)
            elif isinstance(node, PrivateSelect):
                visit(node.left, next_stack)
                visit(node.right, next_stack)
            seen[node.instance_id] = node
            order.append(node)

        for root in self.roots:
            visit(root, frozenset())
        return order

    def _validate(self) -> None:
        self.all_nodes()

    # ------------------------------------------------------------------
    # 活跃实例 (当前公开分支选择下的执行轨迹)
    # ------------------------------------------------------------------
    def active_instances(self) -> List[Mul]:
        """返回当前轨迹下活跃的私密乘法实例 (后序拓扑序, 去重)。"""
        self._validate()
        seen: set[str] = set()
        active: List[Mul] = []

        def visit(node: Node) -> None:
            if node.instance_id in seen:
                # 同一实例被多条边/多个下游引用: 只走一次, 只消费一次。
                return
            seen.add(node.instance_id)
            for pred in node.preds:
                visit(pred)
            if isinstance(node, Mul):
                active.append(node)
            elif isinstance(node, PublicBranch):
                # 公开分支: 未选中一侧整体剪枝, 不占材。
                chosen = node.left if node.selected == "left" else node.right
                visit(chosen)
            elif isinstance(node, PrivateSelect):
                # 私密选择: 两侧均需占材。
                visit(node.left)
                visit(node.right)
            # Join / 普通 Node: 仅沿前驱继续, 无额外动作。

        for root in self.roots:
            visit(root)
        return active

    def get_instance(self, instance_id: str) -> Mul:
        """按编号查找活跃乘法实例, 找不到时抛 UnknownInstanceError。"""
        for mul in self.active_instances():
            if mul.instance_id == instance_id:
                return mul
        raise UnknownInstanceError(
            f"实例 {instance_id!r} 不存在或在当前公开分支轨迹下不活跃"
        )

    def is_active(self, instance_id: str) -> bool:
        return any(m.instance_id == instance_id for m in self.active_instances())
