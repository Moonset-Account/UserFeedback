"""可撤回训练数据存储层（精确有理数实现）。

公开 API：

* :class:`revocable.core.GroupStat`           按“人 × 缺失模式”归组的充分统计量
* :class:`revocable.core.RidgeModel`          含截距、仅斜率正惩罚的岭回归模型
* :class:`revocable.core.EmptyWindowError`    窗口没有任何获准观测时抛出
* :class:`revocable.events.IngestEvent`       带版本的特征/响应入库事件
* :class:`revocable.events.AuthorizationEvent` 授权 / 撤回事件
* :class:`revocable.journal.Journal`          只追加事件日志（样本原文封存处）
* :class:`revocable.store.RetractableStore`   存储层主入口
"""

from .core import EmptyWindowError, GroupStat, RidgeModel
from .events import AuthorizationEvent, IngestEvent
from .journal import Journal
from .store import RetractableStore

__all__ = [
    "GroupStat",
    "RidgeModel",
    "EmptyWindowError",
    "IngestEvent",
    "AuthorizationEvent",
    "Journal",
    "RetractableStore",
]
