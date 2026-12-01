"""简化设备树的总线地址翻译模块。

本模块把一棵“简化设备树”中每层声明的大端无符号单元（Devicetree 风格的
``#address-cells`` / ``#size-cells``）拼成整数地址与长度，再按照每层
``ranges`` 窗口的 ``(子地址, 父地址, 窗口长度)`` 把一段输入字节区间逐层翻译
到根总线。

关键约定（与题面一一对应）：

* 所有窗口都是左闭右开区间 ``[child, child + length)`` /
  ``[parent, parent + length)``；长度为 0 的窗口不提供路径。
* 某层的窗口表为空列表 ``[]`` 表示**恒等映射**（``x -> x``，无边界）。
* 某层缺少 ``ranges`` 表（或显式为 ``None``）表示**映射未知**：经过该层的
  候选路线成为“未决路径”。
* 窗口可以首尾相接；一个请求跨过窗口边界时，输出会在边界处切成若干段，
  根上可能对应若干段。
* 同一输入段的多条候选链若沿整条祖先链得到相同的根地址（总平移量相同），
  合并为一个确定解释（``RootPath.routes`` 保留全部链）。
* 若存在两条已确定且根地址不同的路径，该段判为 ``AMBIGUOUS`` 并保留全部
  不同根路径；否则只要还有未决路径就判为 ``UNKNOWN``；只有所有候选路线都
  在某具体层落入无窗口覆盖的空隙、没有任何能到根的路径时才判为
  ``UNMAPPED``。
* 算法只做区间端点的排序与算术，**绝不按字节展开**，因此可以处理长度远超
  内存的稀疏窗口（任意精度整数）。

公开 API 见本文件末尾的 ``__all__``，README 中有使用示例。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional, Sequence, Union

__all__ = [
    "Status",
    "Window",
    "PathStep",
    "Route",
    "RootPath",
    "StopReason",
    "Segment",
    "StatusRun",
    "Node",
    "DeviceTree",
    "cells_to_int",
    "decode_cells",
    "int_to_cells",
    "encode_cells",
    "translate",
    "translate_raw",
    "maximal_status_runs",
]

U32_MASK = (1 << 32) - 1

# 坐标可以是已经拼好的 int，也可以是大端 u32 单元序列（list/tuple）或
# 每单元 4 字节的大端字节串。
Coord = Union[int, Sequence[int], bytes, bytearray]


class Status(str, Enum):
    """输入区间某一段的翻译结论。"""

    DETERMINED = "determined"  # 确定：恰有一个根解释（多条同根链已合并）
    UNMAPPED = "unmapped"      # 未映射：没有任何能到达根的路径
    UNKNOWN = "unknown"        # 未知：祖先层缺少窗口表，存在未决路径
    AMBIGUOUS = "ambiguous"    # 歧义：存在两条已确定但根地址不同的路径

    @property
    def chinese(self) -> str:
        return {
            Status.DETERMINED: "确定",
            Status.UNMAPPED: "未映射",
            Status.UNKNOWN: "未知",
            Status.AMBIGUOUS: "歧义",
        }[self]


# ---------------------------------------------------------------------------
# 大端单元编解码
# ---------------------------------------------------------------------------


def cells_to_int(cells: Sequence[int]) -> int:
    """把若干个大端无符号 32 位单元依次拼接成一个 Python 整数。

    例如 ``cells_to_int([0x00000001, 0x00000000]) == 0x100000000``。
    """
    value = 0
    for cell in cells:
        if isinstance(cell, bool) or not isinstance(cell, int):
            raise TypeError(f"单元必须是 int，收到 {type(cell).__name__}: {cell!r}")
        if cell < 0 or cell > U32_MASK:
            raise ValueError(f"单元 {cell!r} 超出大端无符号 32 位范围 [0, 2^32-1]")
        value = (value << 32) | cell
    return value


def decode_cells(data: bytes, n_cells: int) -> int:
    """按声明的单元数 ``n_cells`` 从大端字节串（每单元 4 字节）拼出整数。"""
    if isinstance(n_cells, bool) or not isinstance(n_cells, int) or n_cells < 0:
        raise ValueError("n_cells 必须是非负整数")
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data 必须是 bytes/bytearray")
    need = 4 * n_cells
    if len(data) != need:
        raise ValueError(f"字节长度 {len(data)} 与 {n_cells} 个单元所需的 {need} 不符")
    value = 0
    for i in range(n_cells):
        cell = int.from_bytes(bytes(data[i * 4 : (i + 1) * 4]), "big", signed=False)
        value = (value << 32) | cell
    return value


def int_to_cells(value: int, n_cells: int) -> list[int]:
    """把整数拆成 ``n_cells`` 个大端 u32 单元（合成数据时使用）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("value 必须是非负整数")
    if isinstance(n_cells, bool) or not isinstance(n_cells, int) or n_cells < 0:
        raise ValueError("n_cells 必须是非负整数")
    if n_cells == 0:
        if value == 0:
            return []
        raise OverflowError("0 个单元只能表示 0")
    if value >= 1 << (32 * n_cells):
        raise OverflowError(f"{value:#x} 无法放入 {n_cells} 个 u32 单元")
    cells: list[int] = []
    for _ in range(n_cells):
        cells.append(value & U32_MASK)
        value >>= 32
    cells.reverse()
    return cells


def encode_cells(value: int, n_cells: int) -> bytes:
    """把整数编码为 ``n_cells`` 个大端 u32 单元组成的字节串。"""
    return b"".join(cell.to_bytes(4, "big") for cell in int_to_cells(value, n_cells))


def _decode_coord(value: Coord, n_cells: int, what: str) -> int:
    """按某层声明的单元数把一个坐标（int / 单元序列 / 大端字节）解码为整数。"""
    if isinstance(value, bool):
        raise TypeError(f"{what}: 布尔值不是合法坐标")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"{what}: 坐标不能为负: {value}")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) != n_cells:
            raise ValueError(
                f"{what}: 声明 {n_cells} 个单元，但给出 {len(value)} 个单元 {list(value)!r}"
            )
        return cells_to_int(value)
    if isinstance(value, (bytes, bytearray)):
        return decode_cells(bytes(value), n_cells)
    raise TypeError(f"{what}: 不支持的坐标类型 {type(value).__name__}")


# ---------------------------------------------------------------------------
# 设备树模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """一个翻译窗口：子空间 ``[child, child+length)`` -> 父空间
    ``[parent, parent+length)``，映射为平移 ``parent - child``。"""

    child: int
    parent: int
    length: int
    index: int = -1

    def __post_init__(self) -> None:
        for name, v in (("child", self.child), ("parent", self.parent), ("length", self.length)):
            if isinstance(v, bool) or not isinstance(v, int):
                raise TypeError(f"Window.{name} 必须是 int，收到 {type(v).__name__}")
        if self.child < 0 or self.parent < 0:
            raise ValueError("Window 的 child/parent 地址不能为负")
        if self.length < 0:
            raise ValueError("Window.length 不能为负（零长度窗口合法但不提供路径）")

    @property
    def child_end(self) -> int:
        return self.child + self.length

    @property
    def parent_end(self) -> int:
        return self.parent + self.length

    @property
    def offset(self) -> int:
        """该窗口把坐标从子空间平移到父空间的增量。"""
        return self.parent - self.child

    @property
    def active(self) -> bool:
        return self.length > 0

    def contains_child(self, lo: int, hi: int) -> bool:
        """原子区间 ``[lo, hi)`` 是否完整落在本子窗口内。"""
        return self.active and self.child <= lo and hi <= self.child + self.length


@dataclass
class Node:
    """设备树中的一个节点（即一个地址映射层）。

    ``ranges`` 的三种状态是本模块的核心约定：

    * ``None``（默认）——缺少窗口表，映射未知；
    * ``[]``——空窗口表，表示恒等；
    * ``list[Window]``——具体窗口表（零长度窗口会被引擎忽略）。
    """

    name: str
    address_cells: int = 1
    size_cells: int = 1
    ranges: Optional[list[Window]] = None
    parent_name: Optional[str] = None
    parent: Optional["Node"] = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if isinstance(self.address_cells, bool) or not isinstance(self.address_cells, int) or self.address_cells < 0:
            raise ValueError("address_cells 必须是非负整数")
        if isinstance(self.size_cells, bool) or not isinstance(self.size_cells, int) or self.size_cells < 0:
            raise ValueError("size_cells 必须是非负整数")
        if self.ranges is not None and not isinstance(self.ranges, list):
            raise TypeError("Node.ranges 必须是 list[Window]、[] 或 None")
        if self.ranges is not None:
            for w in self.ranges:
                if not isinstance(w, Window):
                    raise TypeError("Node.ranges 中的元素必须是 Window")


class DeviceTree:
    """简化设备树：节点名 -> :class:`Node`，并维护指向根的父链。"""

    def __init__(self, nodes: Mapping[str, Node], root_name: str = "root") -> None:
        self.nodes: dict[str, Node] = dict(nodes)
        self.root_name = root_name
        if root_name not in self.nodes:
            raise KeyError(f"根节点 {root_name!r} 不在节点表中；已知节点: {sorted(self.nodes)}")
        for name, node in self.nodes.items():
            if node.name != name:
                raise ValueError(f"节点字典键 {name!r} 与 Node.name {node.name!r} 不一致")
            if node.parent is not None:
                if node.parent.name not in self.nodes:
                    raise KeyError(f"节点 {name!r} 的父节点 {node.parent.name!r} 不存在")
                node.parent_name = node.parent.name
            elif node.parent_name is not None:
                if node.parent_name not in self.nodes:
                    raise KeyError(f"节点 {name!r} 的父节点 {node.parent_name!r} 不存在")
                node.parent = self.nodes[node.parent_name]
        self.root = self.nodes[root_name]

    @classmethod
    def from_dict(cls, spec: Mapping[str, Mapping[str, Any]], root_name: str = "root") -> "DeviceTree":
        """从简化设备树的字典描述构造树，并按各层声明的单元数解码原始单元。

        每个节点的字典字段：

        * ``address_cells``（默认 1）：本层子地址所用的 u32 单元数；
        * ``size_cells``（默认 1）：本层长度所用的 u32 单元数；
        * ``parent``（根节点省略）：父节点名；
        * ``ranges``：省略或为 ``None`` 表示**缺失表（未知）**；``[]`` 表示
          **恒等**；否则是窗口条目列表。每条目可以是
          ``[child, parent, length]`` 三元组，或
          ``{"child": ..., "parent": ..., "length": ...}``。每个坐标可以是
          已解码的 ``int``、恰好对应声明单元数的 ``list[int]``（大端 u32
          单元），或长度为 ``4*n`` 的大端字节串 ``bytes``。子地址用本节点
          ``address_cells`` 解码，长度用本节点 ``size_cells`` 解码，父地址
          用父节点的 ``address_cells`` 解码。
        """
        if not isinstance(spec, Mapping):
            raise TypeError("spec 必须是 {节点名: 节点描述} 的映射")

        nodes: dict[str, Node] = {}
        raw_tables: dict[str, Optional[list[Any]]] = {}
        present: dict[str, bool] = {}
        for name, raw in spec.items():
            if not isinstance(raw, Mapping):
                raise TypeError(f"节点 {name!r} 的描述必须是映射，收到 {type(raw).__name__}")
            ac = raw.get("address_cells", 1)
            sc = raw.get("size_cells", 1)
            nodes[name] = Node(
                name=name,
                address_cells=int(ac),
                size_cells=int(sc),
                ranges=None,
                parent_name=raw.get("parent"),
            )
            present[name] = "ranges" in raw
            raw_tables[name] = raw.get("ranges")

        tree = cls(nodes, root_name)

        for name, node in nodes.items():
            if not present[name] or raw_tables[name] is None:
                node.ranges = None  # 缺失表 / 显式 null => 映射未知
                continue
            table = raw_tables[name]
            if not isinstance(table, (list, tuple)):
                raise TypeError(f"节点 {name!r} 的 ranges 必须是列表或省略")
            parent_ac = node.parent.address_cells if node.parent is not None else node.address_cells
            windows: list[Window] = []
            for i, entry in enumerate(table):
                child_v, parent_v, length_v = _parse_range_entry(entry, name, i)
                child = _decode_coord(child_v, node.address_cells, f"{name}.ranges[{i}].child")
                parent = _decode_coord(parent_v, parent_ac, f"{name}.ranges[{i}].parent")
                length = _decode_coord(length_v, node.size_cells, f"{name}.ranges[{i}].length")
                windows.append(Window(child=child, parent=parent, length=length, index=i))
            node.ranges = windows
        return tree

    def get(self, start: Union[str, Node]) -> Node:
        if isinstance(start, Node):
            if start.name not in self.nodes:
                raise KeyError(f"节点 {start.name!r} 不属于这棵树")
            return self.nodes[start.name]
        if isinstance(start, str):
            try:
                return self.nodes[start]
            except KeyError:
                raise KeyError(
                    f"未知节点 {start!r}；已知节点: {sorted(self.nodes)}"
                ) from None
        raise TypeError(f"start 必须是节点名(str)或 Node，收到 {type(start).__name__}")

    def translation_layers(self, start: Union[str, Node]) -> list[Node]:
        """返回从查询所在层到根的映射层序列（不含根本身）。

        序列第一个是 ``start``（其 ``ranges`` 把查询所在子空间映射到父空间），
        最后一个是根的直接子节点；到达根后坐标即根总线字节。
        """
        node = self.get(start)
        layers: list[Node] = []
        cur: Optional[Node] = node
        seen: set[str] = set()
        while cur is not None and cur.name != self.root_name:
            if cur.name in seen:
                raise ValueError(f"设备树存在环: {' -> '.join(sorted(seen))}")
            seen.add(cur.name)
            layers.append(cur)
            cur = cur.parent
        if cur is None:
            raise ValueError(f"节点 {node.name!r} 的父链无法到达根 {self.root_name!r}")
        return layers


def _parse_range_entry(entry: Any, node_name: str, i: int) -> tuple[Coord, Coord, Coord]:
    if isinstance(entry, Window):
        return entry.child, entry.parent, entry.length
    if isinstance(entry, Mapping):
        def pick(*keys: str) -> Any:
            for k in keys:
                if k in entry:
                    return entry[k]
            raise KeyError(
                f"{node_name}.ranges[{i}] 缺少字段，需要 {keys[0]} 等之一，"
                f"实际键: {list(entry.keys())}"
            )

        return (
            pick("child", "child_address", "child_addr"),
            pick("parent", "parent_address", "parent_addr"),
            pick("length", "size", "len"),
        )
    if isinstance(entry, (list, tuple)) and len(entry) == 3:
        return entry[0], entry[1], entry[2]
    raise TypeError(
        f"{node_name}.ranges[{i}] 必须是 [child, parent, length] 三元组或映射，"
        f"收到 {entry!r}"
    )


# ---------------------------------------------------------------------------
# 翻译结果模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PathStep:
    """一条路径在某一层经过的步骤。"""

    node: str
    kind: str  # "window" | "identity" | "missing" | "unmapped"
    window_index: Optional[int] = None
    child: Optional[int] = None
    parent: Optional[int] = None
    length: Optional[int] = None


@dataclass(frozen=True)
class Route:
    """一条完整的候选链：逐层步骤 + 从输入坐标空间到根/当前层的总平移量。"""

    steps: tuple[PathStep, ...]
    offset: int


@dataclass(frozen=True)
class RootPath:
    """一个不同的根地址解释。

    若多条候选链沿祖先链得到同一根区间，它们被合并进同一个
    :class:`RootPath` 的 ``routes``。歧义时 ``Segment.paths`` 含至少两个
    ``RootPath``。
    """

    root_start: int
    root_end: int
    routes: tuple[Route, ...] = ()


@dataclass(frozen=True)
class StopReason:
    """未能到根的候选路线的止步原因（诊断用）。"""

    node: str
    reason: str  # "missing_ranges" | "no_covering_window"
    steps: tuple[PathStep, ...] = ()


@dataclass(frozen=True)
class Segment:
    """输入区间 ``[start, end)``（输入地址空间坐标，左闭右开）上的一个
    最大连续翻译段。

    * ``status == DETERMINED``：``root_start/root_end`` 给出唯一合并后的根
      区间，``paths`` 恰有一个 :class:`RootPath`（其 ``routes`` 可能含多条
      同根链）。
    * ``status == AMBIGUOUS``：``root_start/root_end`` 为 ``None``，
      ``paths`` 含至少两个根地址不同的 :class:`RootPath`，每条都保留完整链。
    * ``status == UNKNOWN``：存在到达缺失表的未决路线，``undecided`` 记录
      止步层；``paths`` 为空。
    * ``status == UNMAPPED``：所有候选都在某具体层落入无窗口空隙，``dead``
      记录止步层；``paths`` 为空。
    """

    start: int
    end: int
    status: Status
    root_start: Optional[int] = None
    root_end: Optional[int] = None
    paths: tuple[RootPath, ...] = ()
    undecided: tuple[StopReason, ...] = ()
    dead: tuple[StopReason, ...] = ()

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def is_determined(self) -> bool:
        return self.status is Status.DETERMINED

    @property
    def is_ambiguous(self) -> bool:
        return self.status is Status.AMBIGUOUS


@dataclass(frozen=True)
class StatusRun:
    """相邻且状态相同的 :class:`Segment` 组成的最大状态连续段。"""

    start: int
    end: int
    status: Status
    segments: tuple[Segment, ...]


@dataclass
class _Leaf:
    """探索过程中的终端候选记录（内部使用）。

    ``q_lo/q_hi`` 是该候选在**原始查询坐标空间**中覆盖的区间；
    ``offset`` 是原始坐标 -> 终端所在空间（resolved 时即根空间）的平移量。
    """

    q_lo: int
    q_hi: int
    kind: str  # "resolved" | "unknown" | "unmapped"
    offset: int = 0
    steps: tuple[PathStep, ...] = ()
    stop_node: Optional[str] = None
    reason: Optional[str] = None


# ---------------------------------------------------------------------------
# 核心翻译引擎
# ---------------------------------------------------------------------------


def translate(
    tree: DeviceTree,
    start: Union[str, Node],
    address: int,
    size: int,
) -> list[Segment]:
    """把输入字节区间 ``[address, address + size)`` 从 ``start`` 层的子地址
    空间翻译到根总线。

    返回按输入坐标排序、首尾相接、恰好覆盖整个请求的 :class:`Segment` 列表
    （零长度请求返回空列表）。切分点包含所有相关窗口边界；相邻且完整翻译
    情形相同的原子段会合并为最大连续段。
    """
    if isinstance(address, bool) or not isinstance(address, int):
        raise TypeError("address 必须是 int")
    if isinstance(size, bool) or not isinstance(size, int):
        raise TypeError("size 必须是 int")
    if address < 0:
        raise ValueError("address 不能为负")
    if size < 0:
        raise ValueError("size 不能为负")
    if size == 0:
        return []

    layers = tree.translation_layers(start)
    q_lo0, q_hi0 = address, address + size
    leaves: list[_Leaf] = []

    def explore(
        qlo: int,
        qhi: int,
        k: int,
        offset: int,
        steps: tuple[PathStep, ...],
    ) -> None:
        # 已穿过全部映射层：当前坐标空间就是根总线。
        if k == len(layers):
            leaves.append(_Leaf(qlo, qhi, "resolved", offset, steps))
            return

        node = layers[k]
        table = node.ranges

        # 缺失表 => 映射未知：这条路线到此成为未决路径。
        if table is None:
            new_steps = steps + (PathStep(node.name, "missing"),)
            leaves.append(
                _Leaf(qlo, qhi, "unknown", offset, new_steps, node.name, "missing_ranges")
            )
            return

        # 空窗口表 => 恒等：坐标与平移量不变，继续向上。
        if len(table) == 0:
            new_steps = steps + (PathStep(node.name, "identity"),)
            explore(qlo, qhi, k + 1, offset, new_steps)
            return

        active = [w for w in table if w.length > 0]

        # 非空表但所有窗口长度都是 0 => 零长度窗口不提供路径，此层无覆盖。
        if not active:
            new_steps = steps + (PathStep(node.name, "unmapped"),)
            leaves.append(
                _Leaf(
                    qlo, qhi, "unmapped", offset, new_steps,
                    node.name, "no_covering_window",
                )
            )
            return

        # 当前区间在本层坐标空间中为 [qlo+offset, qhi+offset)。
        ilo, ihi = qlo + offset, qhi + offset

        # 收集本层所有活跃窗口的子区间边界，把当前区间切成“对每个窗口覆盖
        # 关系恒定”的原子段。只处理端点，不展开字节。
        edge_set = {ilo, ihi}
        for w in active:
            edge_set.add(w.child)
            edge_set.add(w.child + w.length)
        bounds = sorted(b for b in edge_set if ilo <= b <= ihi)

        # 用二分把每个窗口映射到它完整覆盖的原子单元下标范围，避免逐单元
        # 扫描全部窗口（窗口数很大时保持近似线性）。
        cell_windows = _windows_per_cell(bounds, active)

        for j, (a, b) in enumerate(zip(bounds, bounds[1:])):
            if b <= a:
                continue
            jlo, jhi = a, b
            containing = cell_windows[j]
            # 原子段映射回原始查询坐标。
            q2lo, q2hi = jlo - offset, jhi - offset

            if not containing:
                new_steps = steps + (PathStep(node.name, "unmapped"),)
                leaves.append(
                    _Leaf(
                        q2lo, q2hi, "unmapped", offset, new_steps,
                        node.name, "no_covering_window",
                    )
                )
                continue

            # 每个包含该原子段的窗口都是一条候选路径（重叠窗口在此分叉）。
            for w in containing:
                new_steps = steps + (
                    PathStep(
                        node.name, "window", w.index,
                        child=w.child, parent=w.parent, length=w.length,
                    ),
                )
                explore(q2lo, q2hi, k + 1, offset + w.offset, new_steps)

    explore(q_lo0, q_hi0, 0, 0, ())

    # 用所有终端记录的端点构造原始查询坐标上的公共切分，使每个原子单元对
    # 每条候选记录要么完全包含、要么完全不包含。
    coords = sorted(
        {q_lo0, q_hi0}
        | {leaf.q_lo for leaf in leaves}
        | {leaf.q_hi for leaf in leaves}
    )
    coord_index = {c: i for i, c in enumerate(coords)}
    n_cells = len(coords) - 1

    # 每条叶子记录覆盖 coords 上的一段单元下标区间，按区间归组到各原子单元，
    # 避免 O(单元数 × 叶子数) 的两两扫描。
    covering_by_cell: list[list[_Leaf]] = [[] for _ in range(n_cells)]
    for leaf in leaves:
        i0 = coord_index[leaf.q_lo]
        i1 = coord_index[leaf.q_hi]
        for ci in range(i0, i1):
            covering_by_cell[ci].append(leaf)

    atomic: list[Segment] = []
    for i, covering in enumerate(covering_by_cell):
        x, y = coords[i], coords[i + 1]
        seg, _sig = _decide_cell(x, y, covering)
        atomic.append(seg)

    return _merge_adjacent(atomic)


def _windows_per_cell(
    bounds: Sequence[int], windows: Sequence[Window]
) -> list[list[Window]]:
    """把窗口分配给 ``bounds`` 切出的原子单元。

    ``bounds`` 为有序去重端点 ``[b0, ..., bM]``，第 ``j`` 个单元是
    ``[b_j, b_{j+1})``（共 ``M`` 个）。窗口 ``[c, e)`` 完整包含单元 j 当且仅当
    ``c <= b_j`` 且 ``b_{j+1} <= e``；用二分把这两个条件翻译成单元下标范围
    ``[lo, hi)``，再把窗口登记到其中每个单元。
    """
    n_cells = len(bounds) - 1
    per_cell: list[list[Window]] = [[] for _ in range(n_cells)]
    for w in windows:
        lo = bisect_left(bounds, w.child)
        # bisect_right(bounds, e) 是值 <= e 的端点数；单元右边界是 b_{j+1}，
        # 故满足 b_{j+1} <= e 的单元下标上界（开）为 bisect_right(...) - 1。
        hi = bisect_right(bounds, w.child_end) - 1
        lo = max(lo, 0)
        hi = min(hi, n_cells)
        for j in range(lo, hi):
            per_cell[j].append(w)
    return per_cell


def translate_raw(
    tree: DeviceTree,
    start: Union[str, Node],
    address_cells: Coord,
    size_cells: Coord,
) -> list[Segment]:
    """``translate`` 的原始单元入口：地址/长度按 ``start`` 层声明的
    ``address_cells`` / ``size_cells`` 从大端单元拼出。

    坐标参数可以是 ``list[int]``（u32 单元，数量须等于声明数）、
    ``bytes``（长度 ``4*n`` 的大端字节）或已经拼好的 ``int``。
    """
    node = tree.get(start)
    address = _decode_coord(address_cells, node.address_cells, "address")
    size = _decode_coord(size_cells, node.size_cells, "size")
    return translate(tree, node, address, size)


def maximal_status_runs(segments: Sequence[Segment]) -> list[StatusRun]:
    """把边界切分后的 :class:`Segment` 列表按相邻相同状态合并成最大状态段。

    注意：``translate`` 返回的段已经按翻译边界切分（跨窗口且根映射不同会
    自然分成多段）；本函数提供题面“最大连续状态段”的粗粒度视图，每个
    :class:`StatusRun` 仍保留其内部的边界段。
    """
    runs: list[StatusRun] = []
    for seg in segments:
        if (
            runs
            and runs[-1].status is seg.status
            and runs[-1].end == seg.start
        ):
            prev = runs[-1]
            runs[-1] = StatusRun(
                start=prev.start,
                end=seg.end,
                status=prev.status,
                segments=prev.segments + (seg,),
            )
        else:
            runs.append(
                StatusRun(seg.start, seg.end, seg.status, (seg,))
            )
    return runs


# ---------------------------------------------------------------------------
# 分类与合并
# ---------------------------------------------------------------------------


def _step_key(steps: Sequence[PathStep]) -> tuple[tuple[str, str, Optional[int]], ...]:
    return tuple((s.node, s.kind, s.window_index) for s in steps)


def _leaf_key(leaf: _Leaf) -> tuple[str, int, tuple[tuple[str, str, Optional[int]], ...], Optional[str]]:
    return (leaf.kind, leaf.offset, _step_key(leaf.steps), leaf.stop_node)


def _to_stop_reasons(leaves: Sequence[_Leaf]) -> tuple[StopReason, ...]:
    reasons = [
        StopReason(node=lf.stop_node or "?", reason=lf.reason or lf.kind, steps=lf.steps)
        for lf in leaves
    ]
    # 去重并保持确定性顺序。
    seen: set[tuple[str, str, tuple[Any, ...]]] = set()
    out: list[StopReason] = []
    for r in reasons:
        key = (r.node, r.reason, _step_key(r.steps))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return tuple(out)


def _decide_cell(x: int, y: int, covering: Sequence[_Leaf]) -> tuple[Segment, tuple[Any, ...]]:
    """对一个公共切分原子单元应用题面的四级优先级。"""
    resolved = [lf for lf in covering if lf.kind == "resolved"]
    unknown = [lf for lf in covering if lf.kind == "unknown"]
    unmapped = [lf for lf in covering if lf.kind == "unmapped"]

    # 已确定路径按总平移量（== 该单元的根区间）分组；同组即沿祖先链汇合。
    groups: dict[int, list[_Leaf]] = {}
    for lf in resolved:
        groups.setdefault(lf.offset, []).append(lf)

    undecided = _to_stop_reasons(unknown)
    dead = _to_stop_reasons(unmapped)
    sig = tuple(sorted(_leaf_key(lf) for lf in covering))

    if len(groups) >= 2:
        # 优先级 1：两条已确定而不同的路径 -> 歧义，保留全部不同根路径。
        paths = tuple(
            RootPath(
                root_start=x + offset,
                root_end=y + offset,
                routes=tuple(Route(steps=lf.steps, offset=lf.offset) for lf in group),
            )
            for offset, group in sorted(groups.items())
        )
        seg = Segment(
            start=x, end=y, status=Status.AMBIGUOUS,
            root_start=None, root_end=None, paths=paths,
            undecided=undecided, dead=dead,
        )
    elif unknown:
        # 优先级 2：没有冲突的确定路径，但仍有未决路径 -> 未知。
        seg = Segment(
            start=x, end=y, status=Status.UNKNOWN,
            undecided=undecided, dead=dead,
        )
    elif groups:
        # 优先级 3：存在能到根的路径且根解释唯一（同根多链已合并）-> 确定。
        offset, group = next(iter(groups.items()))
        path = RootPath(
            root_start=x + offset,
            root_end=y + offset,
            routes=tuple(Route(steps=lf.steps, offset=lf.offset) for lf in group),
        )
        seg = Segment(
            start=x, end=y, status=Status.DETERMINED,
            root_start=x + offset, root_end=y + offset,
            paths=(path,), dead=dead,
        )
    else:
        # 优先级 4：没有任何能到根的路径 -> 未映射。
        seg = Segment(
            start=x, end=y, status=Status.UNMAPPED,
            dead=dead,
        )
    return seg, sig


def _segment_signature(seg: Segment) -> tuple[Any, ...]:
    path_sig = tuple(
        sorted(
            (
                p.root_start - seg.start,
                tuple(sorted(_step_key(r.steps) for r in p.routes)),
            )
            for p in seg.paths
        )
    )
    und_sig = tuple(sorted((r.node, r.reason, _step_key(r.steps)) for r in seg.undecided))
    dead_sig = tuple(sorted((r.node, r.reason, _step_key(r.steps)) for r in seg.dead))
    return (seg.status.value, path_sig, und_sig, dead_sig)


def _combine_adjacent(a: Segment, b: Segment) -> Segment:
    """合并两个坐标相接且翻译情形签名相同的原子段。"""
    paths: list[RootPath] = []
    for pa, pb in zip(a.paths, b.paths):
        # 签名相同保证配对的平移量一致，根区间在边界处首尾相接。
        paths.append(RootPath(root_start=pa.root_start, root_end=pb.root_end, routes=pa.routes))
    if a.status is Status.DETERMINED:
        root_start, root_end = a.root_start, b.root_end
    else:
        root_start = root_end = None

    def _dedupe(reasons: Sequence[StopReason]) -> tuple[StopReason, ...]:
        seen: set[tuple[str, str, tuple[Any, ...]]] = set()
        out: list[StopReason] = []
        for r in reasons:
            key = (r.node, r.reason, _step_key(r.steps))
            if key not in seen:
                seen.add(key)
                out.append(r)
        return tuple(out)

    return Segment(
        start=a.start,
        end=b.end,
        status=a.status,
        root_start=root_start,
        root_end=root_end,
        paths=tuple(paths),
        undecided=_dedupe(a.undecided + b.undecided),
        dead=_dedupe(a.dead + b.dead),
    )


def _merge_adjacent(atomic: Sequence[Segment]) -> list[Segment]:
    merged: list[Segment] = []
    for seg in atomic:
        if merged and merged[-1].end == seg.start and _segment_signature(merged[-1]) == _segment_signature(seg):
            merged[-1] = _combine_adjacent(merged[-1], seg)
        else:
            merged.append(seg)
    return merged
