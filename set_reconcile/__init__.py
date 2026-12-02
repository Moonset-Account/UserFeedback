"""set_reconcile —— 两家机构各自本地调用的集合核对模块。

公开入口：

- :class:`Party`：机构本地参与方，三个方法对应协议三步
  ``prepare_first_batch`` / ``receive_first_batch`` / ``receive_reply``。
- :class:`Mailbox`：进程内可脚本化传输与消息台账，``views()`` 分别列出
  双方各能看到的消息。
- :func:`drive_reconciliation` / :func:`reconcile`：端到端合成驱动，支持
  首批交叉、回包交叉与回包重复送达场景。
- 消息与结果类型：:class:`FirstBatch`、:class:`ReplyBatch`、
  :class:`ReconciliationResult`、:class:`Hit`、:class:`ReconciliationRun`。
- 校验工具：:func:`is_prime`、:func:`normalize_records`、
  :func:`message_to_dict` / :func:`message_from_dict`。

仅使用 Python 标准库；不发起任何网络访问。
"""

from .protocol import (
    __version__,
    DeliveryEvent,
    Envelope,
    FirstBatch,
    Hit,
    InvalidMessageError,
    InvalidParameterError,
    Mailbox,
    MessageRecord,
    Party,
    PartyView,
    ReconcileError,
    ReconciliationResult,
    ReconciliationRun,
    ReplyBatch,
    drive_reconciliation,
    format_views,
    format_view,
    is_prime,
    message_from_dict,
    message_to_dict,
    normalize_records,
    reconcile,
)

__all__ = [
    "__version__",
    "ReconcileError",
    "InvalidParameterError",
    "InvalidMessageError",
    "is_prime",
    "normalize_records",
    "FirstBatch",
    "ReplyBatch",
    "Envelope",
    "DeliveryEvent",
    "MessageRecord",
    "PartyView",
    "Mailbox",
    "Hit",
    "ReconciliationResult",
    "ReconciliationRun",
    "Party",
    "drive_reconciliation",
    "reconcile",
    "message_to_dict",
    "message_from_dict",
    "format_view",
    "format_views",
]
