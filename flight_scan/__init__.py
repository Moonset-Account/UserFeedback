"""扫描规划与复核模块。

把机场本地时间的半开查询区间，按照该机场的 UTC 偏移规则换算成带折返
标记的 UTC 区间；再结合分区 UTC 边界（精确或不精确的宽边界）做剪枝规划；
最后提供基于 UTC 逐条反查的独立复核能力。

所有时间均为 naive datetime，语义为 UTC（航班库存储约定）或机场本地
挂钟时间（查询侧约定），混用由 API 命名区分，不依赖任何第三方库。
"""

from .model import (
    FoldPolicy,
    PieceKind,
    Transition,
    UtcPiece,
    OffsetSchedule,
    AmbiguousLocalTime,
    NonexistentLocalTime,
    merge_intervals,
)
from .planner import (
    Bounds,
    Partition,
    PartitionKind,
    PlannedScan,
    ScanPlan,
    ScanReason,
    SkipCode,
    SkippedPartition,
    intervals_overlap,
    partition_touches_intervals,
    instant_in_intervals,
    plan_scan,
    explain_skips,
)
from .verify import (
    FlightRow,
    ReconcileReport,
    assign_row_to_partition,
    plan_row_ids,
    reference_row_ids,
    reconcile,
)

__all__ = [
    "FoldPolicy",
    "PieceKind",
    "Transition",
    "UtcPiece",
    "OffsetSchedule",
    "AmbiguousLocalTime",
    "NonexistentLocalTime",
    "merge_intervals",
    "Bounds",
    "Partition",
    "PartitionKind",
    "PlannedScan",
    "ScanPlan",
    "SkipCode",
    "SkippedPartition",
    "ScanReason",
    "intervals_overlap",
    "partition_touches_intervals",
    "instant_in_intervals",
    "plan_scan",
    "explain_skips",
    "FlightRow",
    "ReconcileReport",
    "assign_row_to_partition",
    "plan_row_ids",
    "reference_row_ids",
    "reconcile",
]
