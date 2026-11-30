"""反向核算模块（reverse accounting）。

对连续批处理回放的中间聚合结果进行反向求解：给定折叠成不等长区间的
多层整数聚合、分组映射快照、底层已知记录与有限整数域上的未知原始值
（至多 12 个），以及精确撤回引用，求各组在目标区间上的最小/最大净值
及达到两端的轨迹，并报告"各层单独可解但联立冲突"的记录。

本模块只做防御性的一致性核算与约束求解，不生成或执行任何攻击载荷。
"""

from .model import (
    Bucket,
    ConflictReport,
    GroupResult,
    LayerDiagnostic,
    LayerSpec,
    MappingSnapshot,
    Record,
    ReplaySolution,
    Trajectory,
    TrajectoryEvent,
)
from .engine import reverse_replay

__all__ = [
    "Bucket",
    "ConflictReport",
    "GroupResult",
    "LayerDiagnostic",
    "LayerSpec",
    "MappingSnapshot",
    "Record",
    "ReplaySolution",
    "Trajectory",
    "TrajectoryEvent",
    "reverse_replay",
]
