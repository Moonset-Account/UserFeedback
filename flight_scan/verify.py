"""规划复核：规划行集合 vs 逐条换算的独立参照行集合。

复核不复用 ``map_interval`` 的换算结果，而是对每条航班记录从其 UTC
存储时刻 *反向* 换算成本地挂钟时间，再按半开区间与折返策略独立判断
是否命中，从而与规划路径形成两条相互独立的计算链：

* 规划路径：本地查询 -> UTC 区间 -> 分区剪枝 -> 取行；
* 参照路径：每行 UTC -> 本地挂钟 -> 直接判断是否属于查询。

两者行集合必须完全一致；任何差异都会在 ``ReconcileReport`` 中暴露。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .model import FoldPolicy, OffsetSchedule
from .planner import Partition, ScanPlan, instant_in_intervals


@dataclass(frozen=True)
class FlightRow:
    """一条航班记录（航班库按 UTC 存储）。"""

    row_id: str
    utc_time: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.utc_time, datetime):
            raise ValueError("utc_time 必须是 datetime")
        if self.utc_time.tzinfo is not None:
            raise ValueError("航班库统一使用 naive UTC datetime")


def assign_row_to_partition(
    row: FlightRow,
    partitions: list[Partition],
) -> Partition | None:
    """按 UTC 时刻把行放入包含它的分区（半开）。

    宽分区同样按其声明边界放置；不属于任何分区的行返回 None。
    """
    for partition in partitions:
        if partition.bounds.start <= row.utc_time < partition.bounds.end:
            return partition
    return None


def _row_matches_local_query(
    row: FlightRow,
    schedule: OffsetSchedule,
    local_start: datetime,
    local_end: datetime,
    policy: FoldPolicy,
) -> bool:
    """参照路径：从 UTC 反查本地挂钟，独立判断行是否命中查询。

    折返策略只作用于 *重复的本地时刻*（同一挂钟时间存在两个 UTC 瞬间）：
      * 处于歧义 UTC 窗口（fold=1，第二次）的行，仅 SECOND/BOTH 命中；
      * 第一次出现（fold=0）的本地时刻在其 UTC 瞬间是唯一的，任何策略
        都命中；普通时段同理。
    春令时缺口里不存在 UTC 行，因此无需特判。
    """
    wall = schedule.utc_to_local(row.utc_time)
    if not (local_start <= wall < local_end):
        return False

    if not schedule.is_ambiguous_utc(row.utc_time):
        # 普通时刻或重复时刻的第一次：本地表示唯一，始终命中
        return True
    if policy is FoldPolicy.FIRST:
        return False  # 该行是重复挂钟的第二次（fold=1），FIRST 不要
    return True       # SECOND 要第二次，BOTH 两次都要


def reference_row_ids(
    rows: list[FlightRow],
    schedule: OffsetSchedule,
    local_start: datetime,
    local_end: datetime,
    policy: FoldPolicy,
) -> set[str]:
    """逐条 UTC->本地换算得到的参照命中行集合。"""
    return {
        row.row_id
        for row in rows
        if _row_matches_local_query(
            row, schedule, local_start, local_end, policy
        )
    }


def plan_row_ids(
    rows: list[FlightRow],
    plan: ScanPlan,
    partitions: list[Partition],
) -> set[str]:
    """按规划实际执行：只扫描保留分区，再用合并 UTC 区间过滤行。

    模拟真实后台行为——被剪枝分区里的行即使 UTC 落在区间内也取不到；
    扫描到的行还要通过 UTC 区间判定（宽分区会扫进区间外的行）。
    """
    scanned = {p.partition_id for p in plan.scan_partitions()}
    intervals = plan.utc_intervals
    hits: set[str] = set()
    for row in rows:
        owner = assign_row_to_partition(row, partitions)
        if owner is None or owner.partition_id not in scanned:
            continue
        if instant_in_intervals(row.utc_time, intervals):
            # 半开 [s, e)：行的 UTC 时刻等于左边界也算命中
            hits.add(row.row_id)
    return hits


@dataclass(frozen=True)
class ReconcileReport:
    """规划与逐条换算的比对结果。"""

    planned_ids: frozenset[str]
    reference_ids: frozenset[str]
    scanned_partition_ids: frozenset[str]
    skipped_partition_ids: frozenset[str]

    @property
    def matched(self) -> bool:
        return self.planned_ids == self.reference_ids

    @property
    def missing_ids(self) -> frozenset[str]:
        """参照有、规划漏取的行（剪枝过度的信号）。"""
        return self.reference_ids - self.planned_ids

    @property
    def extra_ids(self) -> frozenset[str]:
        """规划取到、参照不应命中的行（剪枝不足或过滤错误的信号）。"""
        return self.planned_ids - self.reference_ids


def reconcile(
    rows: list[FlightRow],
    schedule: OffsetSchedule,
    local_start: datetime,
    local_end: datetime,
    policy: FoldPolicy,
    plan: ScanPlan,
    partitions: list[Partition],
) -> ReconcileReport:
    """执行两条独立计算链并比对行集合。"""
    planned = plan_row_ids(rows, plan, partitions)
    reference = reference_row_ids(
        rows, schedule, local_start, local_end, policy
    )
    return ReconcileReport(
        planned_ids=frozenset(planned),
        reference_ids=frozenset(reference),
        scanned_partition_ids=frozenset(
            p.partition_id for p in plan.scan_partitions()
        ),
        skipped_partition_ids=frozenset(
            s.partition.partition_id for s in plan.skipped
        ),
    )
