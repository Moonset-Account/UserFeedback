"""memory_reclaim 的异常类型。"""

from __future__ import annotations


class ReclaimError(Exception):
    """本模块所有异常的公共基类。"""


class InvalidTreeError(ReclaimError):
    """输入容器树/进程映射不满足题面结构约束。"""


class InfeasibleTargetError(ReclaimError):
    """不存在任何满足释放目标的可选节点组合。

    ``max_freeable`` 给出在不违反活跃叶约束的前提下理论上最多能释放的
    物理页数量，便于调用方判断目标差距。
    """

    def __init__(self, target: int, max_freeable: int) -> None:
        self.target = target
        self.max_freeable = max_freeable
        super().__init__(
            f"无法达到释放目标 {target} 页；满足约束时最多可释放 {max_freeable} 页"
        )


class ConfirmedGenerationError(ReclaimError):
    """确认时提供的世代号早于规划快照世代，属于并发乱序，拒绝执行。"""

    def __init__(self, snapshot_generation: int, observed_generation: int) -> None:
        self.snapshot_generation = snapshot_generation
        self.observed_generation = observed_generation
        super().__init__(
            f"确认世代 {observed_generation} 早于规划快照世代 {snapshot_generation}，"
            "疑似使用了过期数据"
        )
