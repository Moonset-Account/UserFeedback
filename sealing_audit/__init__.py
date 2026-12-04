"""保密印务封后串封核对器（仅基于页签与封套扫描记录）。

本包不处理、不保存、不输出任何正文或收件人姓名；所有标识均为不透明编号
（页编号、封套编号、文件编号、页签编号、页内序号）。
"""

from .models import (
    Page,
    Bundle,
    RecipientPlan,
    EnvelopeScan,
    Problem,
    AuditResult,
    EnvelopePosition,
    ConflictRecord,
    ValidationError,
)
from .auditor import audit_problem, audit_dict, problem_from_dict
from .constants import (
    ALL_CORRECT,
    ALL_MISINSERTED,
    INSUFFICIENT_EVIDENCE,
    CONFLICT,
    VERDICTS,
)

__all__ = [
    "Page",
    "Bundle",
    "RecipientPlan",
    "EnvelopeScan",
    "Problem",
    "AuditResult",
    "EnvelopePosition",
    "ConflictRecord",
    "ValidationError",
    "audit_problem",
    "audit_dict",
    "problem_from_dict",
    "ALL_CORRECT",
    "ALL_MISINSERTED",
    "INSUFFICIENT_EVIDENCE",
    "CONFLICT",
    "VERDICTS",
]
