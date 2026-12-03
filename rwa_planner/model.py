"""光网波长规划：数据模型。

网络由有向光纤段构成；一段光纤在同一方向、同一波长上只容纳一路专线。
普通中继节点必须沿用入波长（波长连续性）；配置转换器的节点仅支持清单
列出的有向波长对，且整站转换槽数有上限。已有专线逐段占用 (链路, 波长)，
必须保留。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, Mapping, Tuple

Node = str
Wavelength = int
Link = Tuple[Node, Node]  # 有向光纤段 (u, v)


class NetworkError(ValueError):
    """网络或申请数据不合法。"""


@dataclass(frozen=True)
class Converter:
    """节点波长转换器。

    pairs:      允许的有向波长对 (入波长, 出波长)；未列出的方向不可用。
    slots:      整站转换槽数上限（每次有向波长转换占用 1 槽）。
    used_slots: 已有业务已占用的槽数，新线路只能使用剩余槽。
    """

    pairs: FrozenSet[Tuple[Wavelength, Wavelength]]
    slots: int
    used_slots: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "pairs", frozenset(self.pairs))
        if self.slots < 0:
            raise NetworkError("转换槽数不能为负")
        if not 0 <= self.used_slots <= self.slots:
            raise NetworkError("已占用转换槽数非法")
        for w_in, w_out in self.pairs:
            if w_in == w_out:
                raise NetworkError("同波长不需要转换，不应出现在转换清单中")


class Network:
    """小型光网：波长集合、有向光纤段、转换器、已有专线占用。"""

    def __init__(self, wavelengths: Iterable[Wavelength]) -> None:
        wavelengths = tuple(wavelengths)
        if not wavelengths:
            raise NetworkError("波长集合不能为空")
        if len(set(wavelengths)) != len(wavelengths):
            raise NetworkError("波长集合存在重复")
        self.wavelengths: Tuple[Wavelength, ...] = wavelengths
        self.links: set[Link] = set()
        self.converters: Dict[Node, Converter] = {}
        self.occupied: set[Tuple[Node, Node, Wavelength]] = set()

    def add_link(self, u: Node, v: Node, *, bidirectional: bool = False) -> "Network":
        """加入有向光纤段 u->v；bidirectional=True 时同时加入反向段。"""
        if u == v:
            raise NetworkError("不允许自环光纤段")
        self.links.add((u, v))
        if bidirectional:
            self.links.add((v, u))
        return self

    def add_converter(
        self,
        node: Node,
        pairs: Iterable[Tuple[Wavelength, Wavelength]],
        slots: int,
        *,
        used_slots: int = 0,
    ) -> "Network":
        self.converters[node] = Converter(frozenset(pairs), slots, used_slots)
        return self

    def add_existing(self, path: Iterable[Node], wavelength: Wavelength) -> "Network":
        """登记一条已有专线：逐段占用 (链路, 波长)，规划时必须保留。"""
        path = tuple(path)
        if wavelength not in self.wavelengths:
            raise NetworkError(f"已有专线使用未知波长 {wavelength!r}")
        if len(path) < 2:
            raise NetworkError("已有专线路径至少需要两个节点")
        for u, v in zip(path, path[1:]):
            if (u, v) not in self.links:
                raise NetworkError(f"已有专线经过未知光纤段 {u}->{v}")
            key = (u, v, wavelength)
            if key in self.occupied:
                raise NetworkError(f"光纤段 {u}->{v} 波长 {wavelength} 被重复占用")
            self.occupied.add(key)
        return self

    def free_wavelengths(self, u: Node, v: Node) -> Tuple[Wavelength, ...]:
        """某有向段上未被已有专线占用的波长（不含新规划线路）。"""
        if (u, v) not in self.links:
            raise NetworkError(f"未知光纤段 {u}->{v}")
        return tuple(w for w in self.wavelengths if (u, v, w) not in self.occupied)


@dataclass(frozen=True)
class Request:
    """一条专线申请。

    rid:      唯一标识。
    source/target: 起终点。
    priority: 优先权（非负整数），第一优化目标按接入申请求和。
    paths:    若干候选简单路径（节点序列，含起终点）。
    """

    rid: str
    source: Node
    target: Node
    priority: int
    paths: Tuple[Tuple[Node, ...], ...] = ()


@dataclass(frozen=True)
class Lightpath:
    """一条已接入线路的逐跳波长方案，可独立回放。

    wavelengths 与 path 的逐跳链路一一对应：第 i 个波长用于
    path[i] -> path[i+1] 这一段。
    """

    path: Tuple[Node, ...]
    wavelengths: Tuple[Wavelength, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", tuple(self.path))
        object.__setattr__(self, "wavelengths", tuple(self.wavelengths))

    @property
    def hops(self) -> Tuple[Link, ...]:
        return tuple(zip(self.path, self.path[1:]))

    @property
    def conversions(self) -> Dict[Node, Tuple[Wavelength, Wavelength]]:
        """发生波长转换的节点 -> (入波长, 出波长)。"""
        return {
            self.path[i]: (self.wavelengths[i - 1], self.wavelengths[i])
            for i in range(1, len(self.path) - 1)
            if self.wavelengths[i - 1] != self.wavelengths[i]
        }

    @property
    def slots(self) -> int:
        """本线路占用的转换槽数。"""
        return len(self.conversions)


@dataclass(frozen=True)
class PlanResult:
    """规划结果。

    admitted:       rid -> 逐跳波长方案。
    rejected:       rid -> 原因代码（no_feasible_path / resource_contention）。
    total_priority: 已接入申请的总优先权（第一目标，最大化）。
    total_slots:    使用的转换槽总数（第二目标，最小化）。
    slot_usage:     各转换节点实际占用的槽数。
    """

    admitted: Mapping[str, Lightpath]
    rejected: Mapping[str, str]
    total_priority: int
    total_slots: int
    slot_usage: Mapping[str, int]
