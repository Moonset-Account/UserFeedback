"""离线路径 MTU 归因的领域模型。

本模块只描述数据与校验，不包含求解逻辑（求解见 :mod:`mtu_attribution.solver`）。

领域约定
--------
* 每条边拥有一个闭区间 MTU 候选域 ``[mtu_min, mtu_max]``（整数）。
* 一条已登记路径是有序的边序列；逐段封装开销与边序列等长。
* 探测报文在进入第 ``i`` 段前的线上尺寸（有效尺寸）::

      effective_0 = original_size
      effective_i = effective_{i-1} + overheads[i]

  开销为正表示封装加头，为负表示解封装消除开销；允许净开销为零，
  也允许不同段的正负开销互相抵消。
* 边 ``i`` 能承载报文当且仅当 ``effective_i <= MTU(edge_i)``。
* 一次探测的候选路径之间必须共享同一份链路参数：所有可行分配共用同一个
  全局 MTU 赋值，只是在「这次探测具体走了哪条候选路径」上可以分歧。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import AbstractSet, Mapping, Sequence


class Observation(str, Enum):
    """三类观测。"""

    DELIVERED = "delivered"
    """明确送达：所选候选路径的每一段都满足有效尺寸 <= 边 MTU。"""

    REJECTED = "rejected"
    """明确尺寸拒绝：所选候选路径上至少一段有效尺寸 > 边 MTU。"""

    TIMEOUT = "timeout"
    """超时：原因未知，不构成任何约束，候选路径也无需选择。"""


@dataclass(frozen=True)
class Edge:
    """一条链路边及其 MTU 候选闭区间。"""

    edge_id: str
    mtu_min: int
    mtu_max: int

    def __post_init__(self) -> None:
        if not isinstance(self.edge_id, str) or not self.edge_id:
            raise InvalidInput("edge_id 必须是非空字符串")
        _require_int(self.mtu_min, "mtu_min")
        _require_int(self.mtu_max, "mtu_max")
        if self.mtu_min <= 0 or self.mtu_max <= 0:
            raise InvalidInput("MTU 必须为正整数")
        if self.mtu_min > self.mtu_max:
            raise InvalidInput(
                f"边 {self.edge_id} 的 mtu_min({self.mtu_min}) > "
                f"mtu_max({self.mtu_max})"
            )


@dataclass(frozen=True)
class Path:
    """一条已登记路径：有序边序列加逐段封装开销。"""

    path_id: str
    edge_ids: tuple[str, ...]
    overheads: tuple[int, ...]

    def __init__(
        self,
        path_id: str,
        edge_ids: Sequence[str],
        overheads: Sequence[int],
    ) -> None:
        if not isinstance(path_id, str) or not path_id:
            raise InvalidInput("path_id 必须是非空字符串")
        edges = tuple(edge_ids)
        if not edges:
            raise InvalidInput(f"路径 {path_id} 至少包含一段边")
        if any(not isinstance(e, str) or not e for e in edges):
            raise InvalidInput(f"路径 {path_id} 存在非法 edge_id")
        if len(edges) != len(tuple(overheads)):
            raise InvalidInput(
                f"路径 {path_id} 的边数({len(edges)})与逐段开销数"
                f"({len(tuple(overheads))})不一致"
            )
        oh = tuple(_require_int(v, "overhead") for v in overheads)
        # dataclass(frozen=True) 下用 object.__setattr__ 赋值。
        object.__setattr__(self, "edge_ids", edges)
        object.__setattr__(self, "overheads", oh)
        object.__setattr__(self, "path_id", path_id)

    def effective_sizes(self, original_size: int) -> tuple[int, ...]:
        """逐段计算进入每段时的线上有效尺寸。"""
        sizes: list[int] = []
        current = original_size
        for overhead in self.overheads:
            current += overhead
            sizes.append(current)
        return tuple(sizes)


@dataclass(frozen=True)
class ProbeRecord:
    """单条探测记录。

    ``candidate_path_ids`` 为该探测可能走过的已登记路径；给出实际边时只放
    一个路径 id，只能确定候选路径时放多个。``overhead`` 由路径自身携带，
    记录之间只共享边的 MTU 参数。
    """

    record_id: str
    observation: Observation
    original_size: int
    candidate_path_ids: tuple[str, ...]
    note: str = ""

    def __init__(
        self,
        record_id: str,
        observation: Observation | str,
        original_size: int,
        candidate_path_ids: Sequence[str],
        note: str = "",
    ) -> None:
        if not isinstance(record_id, str) or not record_id:
            raise InvalidInput("record_id 必须是非空字符串")
        try:
            obs = Observation(observation)
        except ValueError as exc:
            raise InvalidInput(
                f"记录 {record_id} 的观测类型非法: {observation!r}"
            ) from exc
        _require_int(original_size, "original_size")
        if original_size <= 0:
            raise InvalidInput(
                f"记录 {record_id} 的 original_size 必须为正整数"
            )
        candidates = tuple(candidate_path_ids)
        if not candidates:
            raise InvalidInput(f"记录 {record_id} 必须至少给出一条候选路径")
        if any(not isinstance(p, str) or not p for p in candidates):
            raise InvalidInput(f"记录 {record_id} 存在非法候选路径 id")
        if len(set(candidates)) != len(candidates):
            raise InvalidInput(f"记录 {record_id} 的候选路径存在重复")
        object.__setattr__(self, "record_id", record_id)
        object.__setattr__(self, "observation", obs)
        object.__setattr__(self, "original_size", original_size)
        object.__setattr__(self, "candidate_path_ids", candidates)
        object.__setattr__(self, "note", note)


@dataclass(frozen=True)
class AttributionInput:
    """归因库的完整输入：边、已登记路径、探测记录。"""

    edges: tuple[Edge, ...]
    paths: tuple[Path, ...]
    records: tuple[ProbeRecord, ...]

    def __init__(
        self,
        edges: Sequence[Edge],
        paths: Sequence[Path],
        records: Sequence[ProbeRecord],
    ) -> None:
        edge_tuple = tuple(edges)
        path_tuple = tuple(paths)
        record_tuple = tuple(records)
        if not edge_tuple:
            raise InvalidInput("至少需要一条边")
        if not path_tuple:
            raise InvalidInput("至少需要一条已登记路径")
        if not record_tuple:
            raise InvalidInput("至少需要一条探测记录")
        edge_ids = [e.edge_id for e in edge_tuple]
        if len(set(edge_ids)) != len(edge_ids):
            raise InvalidInput("边 id 存在重复")
        path_ids = [p.path_id for p in path_tuple]
        if len(set(path_ids)) != len(path_ids):
            raise InvalidInput("路径 id 存在重复")
        record_ids = [r.record_id for r in record_tuple]
        if len(set(record_ids)) != len(record_ids):
            raise InvalidInput("探测记录 id 存在重复")

        edge_map = {e.edge_id: e for e in edge_tuple}
        path_map: dict[str, Path] = {}
        for path in path_tuple:
            for edge_id in path.edge_ids:
                if edge_id not in edge_map:
                    raise InvalidInput(
                        f"路径 {path.path_id} 引用了未登记的边 {edge_id}"
                    )
            path_map[path.path_id] = path
        for record in record_tuple:
            for path_id in record.candidate_path_ids:
                if path_id not in path_map:
                    raise InvalidInput(
                        f"记录 {record.record_id} 引用了未登记的路径 {path_id}"
                    )
        object.__setattr__(self, "edges", edge_tuple)
        object.__setattr__(self, "paths", path_tuple)
        object.__setattr__(self, "records", record_tuple)
        object.__setattr__(self, "_edge_map", edge_map)
        object.__setattr__(self, "_path_map", path_map)

    @property
    def edge_map(self) -> Mapping[str, Edge]:
        return self._edge_map  # type: ignore[attr-defined,no-any-return]

    @property
    def path_map(self) -> Mapping[str, Path]:
        return self._path_map  # type: ignore[attr-defined,no-any-return]

    def edge_ids(self) -> AbstractSet[str]:
        return set(self.edge_map.keys())


class InvalidInput(ValueError):
    """输入不满足领域约定时抛出。"""


@dataclass(frozen=True)
class BoundEvidence:
    """某个 MTU 界的来源证据，用于让结论与矛盾记录可复算。"""

    record_id: str
    path_id: str
    edge_id: str
    effective_size: int
    kind: str
    """``delivery``（送达给出下界）或 ``rejection``（拒绝给出上界）。"""
    note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "record_id": self.record_id,
            "path_id": self.path_id,
            "edge_id": self.edge_id,
            "effective_size": self.effective_size,
            "kind": self.kind,
            "note": self.note,
        }


@dataclass(frozen=True)
class Contradiction:
    """一条可复算的矛盾记录。

    每条记录都给出：矛盾代码、人类可读说明、参与冲突的记录、复算所需的
    约束证据（含每条边的逐段有效尺寸），以及直接冲突的数值界。
    """

    code: str
    message: str
    record_ids: tuple[str, ...]
    path_ids: tuple[str, ...]
    edge_id: str
    lower_bound: int | None
    upper_bound: int | None
    evidence: tuple[BoundEvidence, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "record_ids": list(self.record_ids),
            "path_ids": list(self.path_ids),
            "edge_id": self.edge_id,
            "lower_bound": self.lower_bound,
            "upper_bound": self.upper_bound,
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass(frozen=True)
class EdgeBounds:
    """一条边在全部可行分配下仍可能取到的 MTU 闭区间。"""

    edge_id: str
    mtu_min: int
    mtu_max: int
    constrained: bool
    """是否被证据收窄（与原始候选域不同）。"""
    lower_sources: tuple[BoundEvidence, ...]
    upper_sources: tuple[BoundEvidence, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "edge_id": self.edge_id,
            "mtu_min": self.mtu_min,
            "mtu_max": self.mtu_max,
            "constrained": self.constrained,
            "lower_sources": [e.to_dict() for e in self.lower_sources],
            "upper_sources": [e.to_dict() for e in self.upper_sources],
        }


@dataclass(frozen=True)
class FaultAttribution:
    """针对一条明确尺寸拒绝记录的归因结论。"""

    record_id: str
    candidate_path_ids: tuple[str, ...]
    possible_fault_edges: tuple[str, ...]
    unique_edge_id: str | None
    """能被证据唯一归因的故障段；无法唯一确定时为 ``None``。"""

    def to_dict(self) -> dict[str, object]:
        return {
            "record_id": self.record_id,
            "candidate_path_ids": list(self.candidate_path_ids),
            "possible_fault_edges": list(self.possible_fault_edges),
            "unique_edge_id": self.unique_edge_id,
        }


@dataclass(frozen=True)
class AttributionResult:
    """归因结果。

    * 可行（``consistent is True``）：``edge_bounds`` 给出各边仍可能的 MTU
      上下界，``faults`` 给出拒绝记录的归因，``contradictions`` 为空。
    * 冲突（``consistent is False``）：``edge_bounds``、``faults`` 为空，
      ``contradictions`` 给出一组可复算的矛盾记录。
    """

    consistent: bool
    edge_bounds: tuple[EdgeBounds, ...]
    faults: tuple[FaultAttribution, ...]
    contradictions: tuple[Contradiction, ...]
    feasible_scenarios: int
    search_nodes: int

    def to_dict(self) -> dict[str, object]:
        return {
            "consistent": self.consistent,
            "edge_bounds": [b.to_dict() for b in self.edge_bounds],
            "faults": [f.to_dict() for f in self.faults],
            "contradictions": [c.to_dict() for c in self.contradictions],
            "feasible_scenarios": self.feasible_scenarios,
            "search_nodes": self.search_nodes,
        }


def _require_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidInput(f"{name} 必须是 int，收到 {type(value).__name__}")
    return value
