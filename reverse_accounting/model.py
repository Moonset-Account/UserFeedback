"""反向核算模块的输入 / 输出数据模型。

所有对象均为不可变数据载体，字段含义见各 ``dataclass`` 文档。
时间桶与聚合区间一律采用左闭右开 ``[start, end)`` 语义。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Bucket:
    """一个底桶（时间桶），左闭右开 ``[start, end)``。"""

    start: int
    end: int

    def contains(self, timestamp: int) -> bool:
        return self.start <= timestamp < self.end


@dataclass(frozen=True)
class MappingSnapshot:
    """分组映射的一个生效快照。

    从 ``effective_at`` 起（含），``key_to_group`` 生效，直到被下一个
    快照取代。较晚的键重映射只影响重映射之后到达的事件，不改变既有
    输入所属分组。
    """

    effective_at: int
    key_to_group: dict[str, str]


@dataclass(frozen=True)
class Record:
    """一条底层记录。

    - 普通插入（``retracts`` 为 None）：
      * 已知值：同时给出 ``value``，不得给出 ``domain``；
      * 未知值：给出 ``domain = (lo, hi)``（含端点的有限整数区间），
        不得给出 ``value``。
    - 撤回记录（``retracts`` 为被撤回记录的 ``record_id``）：
      精确撤回先前一条输入，其取值与分组沿被撤回记录的路由，自身不得
      再指定 ``value`` / ``domain``。
    """

    record_id: str
    timestamp: int
    key: str
    value: Optional[int] = None
    domain: Optional[tuple[int, int]] = None
    retracts: Optional[str] = None

    @property
    def is_retraction(self) -> bool:
        return self.retracts is not None

    @property
    def is_unknown(self) -> bool:
        return self.domain is not None and self.retracts is None


@dataclass(frozen=True)
class LayerSpec:
    """一层聚合的规格。

    一层可把若干相邻底桶折叠为一个（可能不等长的）区间
    ``[interval_start, interval_end)``。``aggregates`` 为
    ``(分组, 区间起点, 区间终点) -> 整数聚合值`` 的稀疏映射；未列出的
    (分组, 区间) 不产生约束。
    """

    name: str
    aggregates: dict[tuple[str, int, int], int]


@dataclass(frozen=True)
class LayerDiagnostic:
    """单层可解性诊断。"""

    layer: str
    feasible: bool
    violated: list[tuple[str, int, int]] = field(default_factory=list)


@dataclass(frozen=True)
class ConflictReport:
    """多层联立冲突报告。

    仅当每一层各自可解、但所有层联立无解时才会产生（``present`` 为
    True）。冲突根源定位到共享变量上的记录与共享底桶。
    """

    present: bool = False
    reason: str = ""
    shared_record_ids: tuple[str, ...] = ()
    shared_buckets: tuple[tuple[int, int], ...] = ()
    conflicting_layers: tuple[str, ...] = ()


@dataclass(frozen=True)
class TrajectoryEvent:
    """轨迹中的一条净事件（撤回以负值呈现）。"""

    record_id: str
    timestamp: int
    key: str
    group: str
    signed_value: int
    kind: str  # "insert" | "retraction"
    bucket: tuple[int, int]


@dataclass(frozen=True)
class Trajectory:
    """达到某个端点净值的完整轨迹。"""

    assignment: dict[str, int]
    events: tuple[TrajectoryEvent, ...]
    net: int


@dataclass(frozen=True)
class GroupResult:
    """单个分组在目标区间上的核算结果。"""

    group: str
    feasible: bool
    min_net: Optional[int] = None
    max_net: Optional[int] = None
    min_trajectory: Optional[Trajectory] = None
    max_trajectory: Optional[Trajectory] = None
    reason: str = ""


@dataclass(frozen=True)
class ReplaySolution:
    """``reverse_replay`` 的完整解。"""

    feasible: bool
    unknown_ids: tuple[str, ...]
    groups: dict[str, GroupResult]
    layer_diagnostics: tuple[LayerDiagnostic, ...]
    conflict: ConflictReport
    witness: Optional[dict[str, int]] = None
    reason: str = ""
