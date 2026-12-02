"""容器组树与进程页映射的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Hashable, Mapping, Sequence

from .errors import InvalidTreeError


@dataclass(frozen=True)
class PageMapping:
    """进程对一个物理页的映射。

    :param page_id: 物理页标识（任意可哈希值，通常为 int/str）。
    :param generation: 该映射由并发输入产生时的世代号，单调递增。
    :param locked: 该映射是否已锁页；锁定页在本次回收中始终驻留。
    """

    page_id: Hashable
    generation: int = 0
    locked: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.generation, int) or isinstance(
            self.generation, bool
        ):
            raise InvalidTreeError(
                f"页 {self.page_id!r} 的世代号必须是整数，得到 {self.generation!r}"
            )
        if self.generation < 0:
            raise InvalidTreeError(
                f"页 {self.page_id!r} 的世代号不能为负：{self.generation}"
            )
        if not isinstance(self.locked, bool):
            raise InvalidTreeError(f"页 {self.page_id!r} 的 locked 必须是布尔值")
        if not isinstance(self.page_id, Hashable):
            raise InvalidTreeError(f"页标识必须可哈希：{self.page_id!r}")


@dataclass(frozen=True)
class Process:
    """驻留在叶子容器上的一个进程。"""

    pid: Hashable
    mappings: tuple[PageMapping, ...] = field(default_factory=tuple)

    @classmethod
    def from_spec(cls, spec: Any) -> "Process":
        if isinstance(spec, Process):
            return spec
        if not isinstance(spec, Mapping):
            raise InvalidTreeError(f"进程定义必须是映射或 Process：{spec!r}")
        if "pid" not in spec:
            raise InvalidTreeError(f"进程缺少 pid 字段：{spec!r}")
        raw_mappings = spec.get("mappings", ())
        mappings = tuple(_coerce_mapping(m, spec["pid"]) for m in raw_mappings)
        return cls(pid=spec["pid"], mappings=mappings)


def _coerce_mapping(raw: Any, pid: Hashable) -> PageMapping:
    if isinstance(raw, PageMapping):
        return raw
    if not isinstance(raw, Mapping):
        raise InvalidTreeError(f"进程 {pid!r} 的映射定义必须是映射：{raw!r}")
    if "page_id" not in raw:
        raise InvalidTreeError(f"进程 {pid!r} 的映射缺少 page_id：{raw!r}")
    return PageMapping(
        page_id=raw["page_id"],
        generation=int(raw.get("generation", 0)),
        locked=bool(raw.get("locked", False)),
    )


class Node:
    """容器组树节点。

    :param node_id: 节点号（任意可哈希、可比较的值，通常为 int/str）。
    :param children: 子容器组；为空表示叶子。
    :param processes: 仅叶子允许驻留进程。
    :param abort_cost: 可中止节点的业务损失；``None`` 表示该节点不可中止。
    :param min_active_leaves: 回收后本节点子树内至少保留的活跃叶数。
    """

    def __init__(
        self,
        node_id: Hashable,
        *,
        children: "Sequence[Node] | None" = None,
        processes: "Sequence[Process | Mapping[str, Any]] | None" = None,
        abort_cost: "int | float | None" = None,
        min_active_leaves: int = 0,
    ) -> None:
        if not isinstance(node_id, Hashable):
            raise InvalidTreeError(f"节点号必须可哈希：{node_id!r}")
        self.node_id = node_id
        self.children: tuple[Node, ...] = tuple(children or ())
        self.processes: tuple[Process, ...] = tuple(
            Process.from_spec(p) for p in (processes or ())
        )
        self.abort_cost = abort_cost
        self.min_active_leaves = min_active_leaves
        self.parent: "Node | None" = None
        self.is_leaf = not self.children

        self._validate_local()
        for child in self.children:
            if child.parent is not None:
                raise InvalidTreeError(
                    f"节点 {child.node_id!r} 同时挂在多个父节点下"
                )
            child.parent = self

    # ------------------------------------------------------------------ #
    # 校验
    # ------------------------------------------------------------------ #
    def _validate_local(self) -> None:
        if not isinstance(self.min_active_leaves, int) or isinstance(
            self.min_active_leaves, bool
        ):
            raise InvalidTreeError(
                f"节点 {self.node_id!r} 的 min_active_leaves 必须是整数"
            )
        if self.min_active_leaves < 0:
            raise InvalidTreeError(
                f"节点 {self.node_id!r} 的 min_active_leaves 不能为负"
            )
        if self.abort_cost is not None:
            if isinstance(self.abort_cost, bool) or not isinstance(
                self.abort_cost, (int, float)
            ):
                raise InvalidTreeError(
                    f"节点 {self.node_id!r} 的 abort_cost 必须是数值或 None"
                )
            if self.abort_cost < 0:
                raise InvalidTreeError(
                    f"节点 {self.node_id!r} 的业务损失不能为负：{self.abort_cost}"
                )
        if not self.is_leaf and self.processes:
            raise InvalidTreeError(
                f"非叶子节点 {self.node_id!r} 上不允许驻留进程"
            )
        if self.min_active_leaves > self.subtree_leaf_count:
            raise InvalidTreeError(
                f"节点 {self.node_id!r} 要求保留 {self.min_active_leaves} 个活跃叶，"
                f"但其子树只有 {self.subtree_leaf_count} 个叶子"
            )

    def validate_tree(self) -> None:
        """整棵树的全局校验：编号唯一、保留约束可满足、无环。"""
        seen: set[Hashable] = set()
        total_leaves = 0
        for index, node in enumerate(self.iter_nodes()):
            if node.node_id in seen:
                raise InvalidTreeError(f"节点号重复：{node.node_id!r}")
            seen.add(node.node_id)
            if node.is_leaf:
                total_leaves += 1
            # 深度由 parent 链长度决定；若存在环，iter_nodes 本身走不到回头节点，
            # 这里再用 parent 链做一次显式防护。
            depth = 0
            ancestor = node.parent
            while ancestor is not None:
                depth += 1
                if depth > index + 1:
                    raise InvalidTreeError("容器树中检测到环")
                ancestor = ancestor.parent
        for node in self.iter_nodes():
            if node.min_active_leaves > node.subtree_leaf_count:
                raise InvalidTreeError(
                    f"节点 {node.node_id!r} 要求保留 {node.min_active_leaves} 个活跃叶，"
                    f"但其子树只有 {node.subtree_leaf_count} 个叶子"
                )
            if node.is_leaf:
                pids_seen: set[Hashable] = set()
                for proc in node.processes:
                    if proc.pid in pids_seen:
                        raise InvalidTreeError(
                            f"叶 {node.node_id!r} 上进程号重复：{proc.pid!r}"
                        )
                    pids_seen.add(proc.pid)
                    for mapping in proc.mappings:
                        # PageMapping 构造已校验类型，这里显式复核世代口径。
                        if mapping.generation < 0:
                            raise InvalidTreeError(
                                f"进程 {proc.pid!r} 的页 {mapping.page_id!r} "
                                f"世代号为负：{mapping.generation}"
                            )

    # ------------------------------------------------------------------ #
    # 遍历与派生属性
    # ------------------------------------------------------------------ #
    def iter_nodes(self) -> "tuple[Node, ...]":
        ordered: list[Node] = []
        stack: list[Node] = [self]
        while stack:
            node = stack.pop()
            ordered.append(node)
            stack.extend(reversed(node.children))
        return tuple(ordered)

    @property
    def depth(self) -> int:
        result = 0
        ancestor = self.parent
        while ancestor is not None:
            result += 1
            ancestor = ancestor.parent
        return result

    @property
    def subtree_leaf_count(self) -> int:
        if self.is_leaf:
            return 1
        return sum(child.subtree_leaf_count for child in self.children)

    @property
    def all_mappings(self) -> tuple[PageMapping, ...]:
        if self.is_leaf:
            return tuple(m for proc in self.processes for m in proc.mappings)
        return tuple(m for child in self.children for m in child.all_mappings)

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        kind = "leaf" if self.is_leaf else f"{len(self.children)} children"
        return f"Node({self.node_id!r}, {kind})"


def build_tree(spec: Mapping[str, Any]) -> Node:
    """从类字典规格构建容器树。

    规格字段::

        node_id: 任意可哈希节点号
        abort_cost: 数值或省略（不可中止）
        min_active_leaves: 整数，默认 0
        processes: 仅叶子，[{"pid": ..., "mappings": [
            {"page_id": ..., "generation": 0, "locked": False}, ...]}]
        children: 子节点规格列表
    """
    if not isinstance(spec, Mapping):
        raise InvalidTreeError(f"树规格必须是映射：{spec!r}")
    if "node_id" not in spec:
        raise InvalidTreeError(f"节点规格缺少 node_id：{spec!r}")
    child_specs = spec.get("children", ())
    children = tuple(build_tree(child) for child in child_specs)
    node = Node(
        node_id=spec["node_id"],
        children=children,
        processes=spec.get("processes"),
        abort_cost=spec.get("abort_cost"),
        min_active_leaves=int(spec.get("min_active_leaves", 0)),
    )
    node.validate_tree()
    return node
