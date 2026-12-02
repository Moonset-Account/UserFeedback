"""根目录兼容入口：``import reconcile`` 等价于 ``import set_reconcile``。

核心实现位于 :mod:`set_reconcile.protocol`，公开 API 由
:mod:`set_reconcile` 包统一导出。本文件仅做转发，便于以
``reconcile`` 作为模块名调用。
"""

from set_reconcile import (  # noqa: F401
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
