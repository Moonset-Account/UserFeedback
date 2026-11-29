"""急诊审批席位回执核对模块（仅处理合成事件）。

公开 API 见 README。
"""

from .audit import AuditResult, audit_receipts
from .model import (
    Adoption,
    BASIS_CURRENT,
    BASIS_STALE_GRACE,
    Decision,
    Duty,
    Handover,
    Receipt,
    Rejection,
    Request,
    RequestAudit,
    REASON_DUPLICATE_IDENTITY,
    REASON_GRACE_EXPIRED,
    REASON_NOT_ON_DUTY,
    REASON_REISSUED,
    REASON_SUBSTITUTE_REVOKED,
    REASON_UNKNOWN_REQUEST,
    REASON_UNKNOWN_VERSION,
    REASON_VERSION_FUTURE,
    DUTY_MAKEUP,
    DUTY_REGULAR,
    DUTY_SUBSTITUTE,
)
from .seat import SeatContext

__all__ = [
    "AuditResult",
    "SeatContext",
    "Handover",
    "Duty",
    "Request",
    "Receipt",
    "Decision",
    "Adoption",
    "Rejection",
    "RequestAudit",
    "audit_receipts",
    "BASIS_CURRENT",
    "BASIS_STALE_GRACE",
    "DUTY_MAKEUP",
    "DUTY_REGULAR",
    "DUTY_SUBSTITUTE",
    "REASON_DUPLICATE_IDENTITY",
    "REASON_GRACE_EXPIRED",
    "REASON_NOT_ON_DUTY",
    "REASON_REISSUED",
    "REASON_SUBSTITUTE_REVOKED",
    "REASON_UNKNOWN_REQUEST",
    "REASON_UNKNOWN_VERSION",
    "REASON_VERSION_FUTURE",
]
