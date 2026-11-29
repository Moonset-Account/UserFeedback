"""离散时间迁移规划器（归档服务机房切换）。

公开 API：
    LinkKind / BlockKind / ActionKind / LogStatus / CheckKind  -- 枚举
    Link / LogEntry / SnapshotBlock                            -- 输入数据类
    Problem                                                    -- 问题定义（含校验）
    ScheduledAction / Plan / BeatRecord / LogOutcome / ReplayReport
    solve(problem)                       -- 求最早安全切换方案
    replay_and_verify(problem, plan)     -- 逐拍回放并独立复核
    earliest_safe_switch(problem)        -- 便捷封装：(plan, report)
"""

from .model import (
    ActionKind,
    BlockKind,
    Link,
    LinkKind,
    LogEntry,
    LogStatus,
    Problem,
    SnapshotBlock,
)
from .planner import Plan, ScheduledAction, earliest_safe_switch, solve
from .verify import BeatRecord, CheckKind, LogOutcome, ReplayReport, replay_and_verify

__all__ = [
    "LinkKind",
    "BlockKind",
    "ActionKind",
    "LogStatus",
    "CheckKind",
    "Link",
    "LogEntry",
    "SnapshotBlock",
    "Problem",
    "ScheduledAction",
    "Plan",
    "BeatRecord",
    "LogOutcome",
    "ReplayReport",
    "solve",
    "replay_and_verify",
    "earliest_safe_switch",
]
