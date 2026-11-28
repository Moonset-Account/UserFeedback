"""终端审计分区换盘离线复核库。

只做离线的证据一致性判断：输入均为"已经验签"的尾签/首签与双人
维护记录，本库不执行任何密码学验签、不联网、不读取凭据。

公开入口见 :mod:`terminal_audit_review.review`。
"""

from .models import (
    Finding,
    Gap,
    GapKind,
    HeadSignature,
    MaintenanceRecord,
    ReviewInput,
    ReviewResult,
    TailSignature,
)
from .review import OfflineReviewer, gap_label, review

__all__ = [
    "Finding",
    "Gap",
    "GapKind",
    "HeadSignature",
    "MaintenanceRecord",
    "OfflineReviewer",
    "ReviewInput",
    "ReviewResult",
    "TailSignature",
    "gap_label",
    "review",
]

__version__ = "1.0.0"
