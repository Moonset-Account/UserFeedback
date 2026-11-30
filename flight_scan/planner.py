"""分区剪枝规划。

航班库按 UTC 时间分区。每个分区给出一组半开 UTC 边界，分两类：

* ``PRECISE``：边界就是分区的真实 UTC 范围，可精确判断是否与查询相交。
* ``WIDE``：元数据不精确，边界只是真实范围的 *外层包络*。此时只能做
  “完全不相交才跳过”的保守剪枝——只要宽边界与查询 UTC 区间有任何
  重叠，就必须整区继续扫描，由后续逐条换算过滤。

春令时缺口（本地时间不存在）天然没有任何记录；映射片段之间的 UTC
“空洞”同样不含本查询的行，精确分区落入空洞时可以跳过。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from .model import FoldPolicy, OffsetSchedule, UtcPiece, merge_intervals


class PartitionKind(Enum):
    PRECISE = "precise"  # 边界精确
    WIDE = "wide"        # 边界为不精确的宽包络，必须保守扫描


class SkipCode(Enum):
    """分区被跳过的原因。"""

    BEFORE_QUERY = "before_query"        # 整个分区早于查询 UTC 区间
    AFTER_QUERY = "after_query"          # 整个分区晚于查询 UTC 区间
    IN_HOLE = "in_hole"                  # 精确分区落在映射片段之间的空洞
    DISJOINT_WIDE = "disjoint_wide"      # 宽包络与查询完全不相交


class ScanReason(Enum):
    """分区被保留扫描的原因。"""

    PRECISE_HIT = "precise_hit"    # 精确分区与查询 UTC 区间相交
    WIDE_OVERLAP = "wide_overlap"  # 宽边界包络与查询相交，保守整区扫描
    WIDE_FULL = "wide_full"        # 无有效 UTC 区间（全缺口查询）时仍扫描宽分区


@dataclass(frozen=True)
class Bounds:
    """半开 UTC 边界 [start, end)。"""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError("边界起点不能晚于终点")


@dataclass(frozen=True)
class Partition:
    """一个航班库分区。"""

    partition_id: str
    bounds: Bounds
    kind: PartitionKind


@dataclass(frozen=True)
class PlannedScan:
    partition: Partition
    reason: ScanReason


@dataclass(frozen=True)
class SkippedPartition:
    partition: Partition
    code: SkipCode
    detail: str


@dataclass(frozen=True)
class ScanPlan:
    """一次查询的完整规划结果。

    Attributes:
        pieces: 带折返/缺口标记的本地->UTC 映射片段。
        utc_intervals: 合并后的 UTC 半开区间，供分区剪枝使用。
        scans: 必须扫描的分区（含原因）。
        skipped: 被跳过的分区（含逐条解释）。
    """

    pieces: tuple[UtcPiece, ...]
    utc_intervals: tuple[tuple[datetime, datetime], ...]
    scans: tuple[PlannedScan, ...]
    skipped: tuple[SkippedPartition, ...]

    def scan_partitions(self) -> tuple[Partition, ...]:
        return tuple(s.partition for s in self.scans)

    def skip_map(self) -> dict[str, SkippedPartition]:
        return {s.partition.partition_id: s for s in self.skipped}


def intervals_overlap(
    a: tuple[datetime, datetime],
    b: tuple[datetime, datetime],
) -> bool:
    """两个半开区间是否有公共内部点（相接不算相交）。"""
    return a[0] < b[1] and b[0] < a[1]


def partition_touches_intervals(
    bound: tuple[datetime, datetime],
    intervals: tuple[tuple[datetime, datetime], ...],
) -> bool:
    """分区是否可能含有区间内的行。

    与 ``intervals_overlap`` 不同，半开区间在端点相接时，分区仍持有
    该边界时刻的行（行的 UTC 时刻等于区间左边界即命中），因此
    ``bound.end == interval.start`` 必须算作命中而不能剪枝。
    """
    for start, end in intervals:
        if bound[0] < end and start < bound[1]:
            return True
    return False


def instant_in_intervals(
    instant: datetime,
    intervals: tuple[tuple[datetime, datetime], ...],
) -> bool:
    """UTC 瞬间是否落在任一[start, end)半开区间内（含左边界）。"""
    return any(start <= instant < end for start, end in intervals)


def plan_scan(
    schedule: OffsetSchedule,
    local_start: datetime,
    local_end: datetime,
    policy: FoldPolicy,
    partitions: list[Partition],
) -> ScanPlan:
    """生成分区扫描规划。

    步骤：
      1. 本地半开区间 -> 带标记的 UTC 映射片段（缺口片段 UTC 为空）。
      2. 合并非空片段得到剪枝用 UTC 区间。
      3. 逐分区判定：宽边界只做“完全不相交才跳过”的保守剪枝；
         精确分区要求至少与一个 UTC 区间真正相交。
    """
    pieces = tuple(schedule.map_interval(local_start, local_end, policy))
    utc_intervals = tuple(
        merge_intervals(
            [
                (p.utc_start, p.utc_end)
                for p in pieces
                if not p.is_empty_utc
            ]
        )
    )

    scans: list[PlannedScan] = []
    skipped: list[SkippedPartition] = []

    for partition in sorted(partitions, key=lambda p: p.bounds.start):
        bound = (partition.bounds.start, partition.bounds.end)

        if partition.kind is PartitionKind.WIDE:
            decision = _decide_wide(bound, utc_intervals)
        else:
            decision = _decide_precise(bound, utc_intervals)

        if isinstance(decision, ScanReason):
            scans.append(PlannedScan(partition, decision))
        else:
            skipped.append(
                SkippedPartition(partition, decision, _explain(partition, decision))
            )

    return ScanPlan(
        pieces=pieces,
        utc_intervals=utc_intervals,
        scans=tuple(scans),
        skipped=tuple(skipped),
    )


def _decide_wide(
    bound: tuple[datetime, datetime],
    utc_intervals: tuple[tuple[datetime, datetime], ...],
) -> ScanReason | SkipCode:
    """宽边界分区：包络相交即扫描；没有任何有效区间时保守整区扫描。"""
    if not utc_intervals:
        # 查询整体落在缺口内时没有 UTC 行，但元数据不精确，不能据此剪枝
        return ScanReason.WIDE_FULL
    if partition_touches_intervals(bound, utc_intervals):
        return ScanReason.WIDE_OVERLAP
    # 宽分区只做“完全不相交才跳过”，原因统一记为 DISJOINT_WIDE
    return SkipCode.DISJOINT_WIDE


def _decide_precise(
    bound: tuple[datetime, datetime],
    utc_intervals: tuple[tuple[datetime, datetime], ...],
) -> ScanReason | SkipCode:
    """精确分区：与任一 UTC 区间相接或相交才扫描，否则（含落入空洞）跳过。"""
    if partition_touches_intervals(bound, utc_intervals):
        return ScanReason.PRECISE_HIT
    if not utc_intervals:
        # 全缺口查询：精确分区确定不含任何行
        return SkipCode.IN_HOLE
    side = _disjoint_side(bound, utc_intervals)
    if side in (SkipCode.BEFORE_QUERY, SkipCode.AFTER_QUERY):
        return side
    # 被前后区间夹住、又不与任何区间相交 -> 位于映射空洞
    return SkipCode.IN_HOLE


def _disjoint_side(
    bound: tuple[datetime, datetime],
    utc_intervals: tuple[tuple[datetime, datetime], ...],
) -> SkipCode:
    earliest = utc_intervals[0][0]
    latest = utc_intervals[-1][1]
    # 与 partition_touches_intervals 对偶：相接（==）已被算作命中，
    # 只有严格落在外侧才是 before/after，其余被区间夹住的归入空洞。
    if bound[1] < earliest:
        return SkipCode.BEFORE_QUERY
    if bound[0] > latest:
        return SkipCode.AFTER_QUERY
    return SkipCode.IN_HOLE


def _explain(partition: Partition, code: SkipCode) -> str:
    b = partition.bounds
    span = f"[{b.start:%Y-%m-%d %H:%M}, {b.end:%Y-%m-%d %H:%M})"
    if code is SkipCode.BEFORE_QUERY:
        return f"分区 {partition.partition_id} {span} 整体早于查询 UTC 区间，半开边界相接也不相交"
    if code is SkipCode.AFTER_QUERY:
        return f"分区 {partition.partition_id} {span} 整体晚于查询 UTC 区间，半开边界相接也不相交"
    if code is SkipCode.IN_HOLE:
        return (
            f"分区 {partition.partition_id} {span} 是精确分区，但落在折返/缺口映射之间的 "
            "UTC 空洞内，该时段没有属于本查询的本地记录"
        )
    return (
        f"分区 {partition.partition_id} {span} 仅提供宽边界包络，且包络与查询 UTC 区间"
        "完全不相交，可保守剪枝"
    )


def explain_skips(plan: ScanPlan) -> list[str]:
    """返回所有跳过分区的人类可读解释（规划结果的复核入口）。"""
    return [f"{s.code.value}: {s.detail}" for s in plan.skipped]
