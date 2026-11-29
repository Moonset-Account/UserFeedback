"""柜台档案副本签认的纯事件核查接口（公开 API）。

快速上手::

    from attestation import (
        FieldGroup, FieldSpec,
        ReadbackReceipt, ConfirmationReceipt, FieldCorrection, AgentChange,
        AllGroupsReconfirmation, verify,
    )

    report = verify(groups, effective_versions=1,
                    readbacks=readbacks, confirmations=confirmations)
    for group_id, result in report.groups.items():
        print(group_id, result.missing_attestations)
"""

from __future__ import annotations

from .engine import (
    CONFIRMATION_ORPHAN,
    CONFIRMATION_VALID,
    CONFIRMATION_VOID,
    EVIDENCE_CONTENT_MISMATCH,
    EVIDENCE_CURRENT,
    EVIDENCE_STALE_VERSION,
    EVIDENCE_SUPERSEDED_BY_CORRECTION,
    EVIDENCE_UNKNOWN_FIELD,
    EVIDENCE_UNKNOWN_GROUP,
    REASON_BOUND_EVIDENCE_UNUSABLE,
    REASON_CONFIRMATION_BEFORE_READBACK,
    REASON_CONTENT_MISMATCH,
    REASON_CORRECTION,
    REASON_NOT_PRINCIPAL,
    REASON_ORPHAN_READBACK,
    REASON_STALE_VERSION,
    Anomaly,
    ConfirmationStatus,
    GroupVerification,
    ReadbackEvidence,
    VerificationReport,
    verify,
    verify_events,
)
from .events import (
    AgentChange,
    ConfirmationReceipt,
    FieldCorrection,
    FieldGroup,
    FieldSpec,
    ReadbackReceipt,
    ReconfirmationPolicy,
)
from .policies import (
    AllGroupsReconfirmation,
    CallableReconfirmationPolicy,
    ConfiguredGroupsReconfirmation,
    NoReconfirmation,
)

__all__ = [
    # 事件与字段模型
    "FieldSpec",
    "FieldGroup",
    "ReadbackReceipt",
    "ConfirmationReceipt",
    "FieldCorrection",
    "AgentChange",
    "ReconfirmationPolicy",
    # 策略
    "AllGroupsReconfirmation",
    "NoReconfirmation",
    "ConfiguredGroupsReconfirmation",
    "CallableReconfirmationPolicy",
    # 引擎入口与输出
    "verify",
    "verify_events",
    "VerificationReport",
    "GroupVerification",
    "ReadbackEvidence",
    "ConfirmationStatus",
    "Anomaly",
    # 读回状态
    "EVIDENCE_CURRENT",
    "EVIDENCE_SUPERSEDED_BY_CORRECTION",
    "EVIDENCE_STALE_VERSION",
    "EVIDENCE_CONTENT_MISMATCH",
    "EVIDENCE_UNKNOWN_GROUP",
    "EVIDENCE_UNKNOWN_FIELD",
    # 确认状态与失效原因
    "CONFIRMATION_VALID",
    "CONFIRMATION_VOID",
    "CONFIRMATION_ORPHAN",
    "REASON_BOUND_EVIDENCE_UNUSABLE",
    "REASON_CORRECTION",
    "REASON_STALE_VERSION",
    "REASON_CONTENT_MISMATCH",
    "REASON_NOT_PRINCIPAL",
    "REASON_ORPHAN_READBACK",
    "REASON_CONFIRMATION_BEFORE_READBACK",
]
