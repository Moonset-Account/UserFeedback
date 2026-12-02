"""不可变有向图与分片映射。

顶点 id 可以是任意可哈希、可比较的 Python 对象（典型为 ``int`` 或 ``str``）。
边权必须是 Python ``int``（允许负数与零），平行边通过不同 ``edge_id`` 区分。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class Edge:
    """一条有向边。

    :param edge_id: 边的稳定标识；同一起终点的平行边必须使用不同 id。
    :param src: 起点顶点 id。
    :param dst: 终点顶点 id。
    :param weight: 有符号整数边权。
    """

    edge_id: Any
    src: Any
    dst: Any
    weight: int

    def __post_init__(self) -> None:
        if not isinstance(self.weight, int) or isinstance(self.weight, bool):
            raise TypeError(f"edge weight must be an int, got {type(self.weight)!r}")
        if self.src == self.dst and self.edge_id is None:
            raise ValueError("self-loop edge requires an explicit edge_id")


class Graph:
    """不可变加权有向图。"""

    def __init__(self, vertices: Iterable[Any], edges: Iterable[Edge] = ()) -> None:
        self._vertices = tuple(vertices)
        if len(set(self._vertices)) != len(self._vertices):
            raise ValueError("duplicate vertex ids")
        if not self._vertices:
            raise ValueError("graph must contain at least one vertex")
        self._vset = set(self._vertices)

        out: dict[Any, list[Edge]] = {v: [] for v in self._vertices}
        seen_edge_ids: set[Any] = set()
        edge_list: list[Edge] = []
        edge_by_id: dict[Any, Edge] = {}
        for e in edges:
            if not isinstance(e, Edge):
                raise TypeError(f"expected Edge, got {type(e)!r}")
            if e.src not in self._vset or e.dst not in self._vset:
                raise KeyError(f"edge {e!r} references an unknown vertex")
            if e.edge_id in seen_edge_ids:
                raise ValueError(f"duplicate edge_id: {e.edge_id!r}")
            seen_edge_ids.add(e.edge_id)
            out[e.src].append(e)
            edge_list.append(e)
            edge_by_id[e.edge_id] = e
        self._edges: tuple[Edge, ...] = tuple(edge_list)
        self._edge_by_id: Mapping[Any, Edge] = edge_by_id
        # 出边按 (dst, edge_id) 稳定排序，保证遍历确定。
        for v in self._vertices:
            out[v].sort(key=lambda e: (e.dst, e.edge_id))
        self._out: Mapping[Any, tuple[Edge, ...]] = {
            v: tuple(out[v]) for v in self._vertices
        }

    @property
    def vertices(self) -> tuple[Any, ...]:
        return self._vertices

    @property
    def edges(self) -> tuple[Edge, ...]:
        return self._edges

    def outgoing(self, vertex: Any) -> tuple[Edge, ...]:
        """返回顶点的全部出边（确定顺序）。"""
        if vertex not in self._vset:
            raise KeyError(vertex)
        return self._out[vertex]

    def edge(self, edge_id: Any) -> Edge:
        """按 id 查找边。"""
        return self._edge_by_id[edge_id]

    def has_vertex(self, vertex: Any) -> bool:
        return vertex in self._vset

    def __len__(self) -> int:
        return len(self._vertices)

    def __contains__(self, vertex: Any) -> bool:
        return vertex in self._vset


class PartitionMap:
    """顶点到分片 id 的映射。"""

    def __init__(self, mapping: Mapping[Any, Any]) -> None:
        self._mapping = dict(mapping)
        self._partitions: dict[Any, list[Any]] = {}
        for v, p in self._mapping.items():
            self._partitions.setdefault(p, []).append(v)
        for p in self._partitions:
            self._partitions[p].sort()  # 同分片内确定的顶点顺序

    @classmethod
    def balanced(cls, vertices: Iterable[Any], num_partitions: int) -> "PartitionMap":
        """按顶点顺序轮询分配，构造 ``num_partitions`` 个均衡分片。"""
        if num_partitions <= 0:
            raise ValueError("num_partitions must be positive")
        verts = list(vertices)
        return cls({v: i % num_partitions for i, v in enumerate(verts)})

    def partition_of(self, vertex: Any) -> Any:
        return self._mapping[vertex]

    def vertices_of(self, partition: Any) -> tuple[Any, ...]:
        return tuple(self._partitions.get(partition, ()))

    @property
    def partitions(self) -> tuple[Any, ...]:
        """全部分片 id，按自然顺序排列。"""
        return tuple(sorted(self._partitions))

    def as_dict(self) -> dict[Any, Any]:
        return dict(self._mapping)

    def __getitem__(self, vertex: Any) -> Any:
        return self.partition_of(vertex)

    def __len__(self) -> int:
        return len(self._mapping)
