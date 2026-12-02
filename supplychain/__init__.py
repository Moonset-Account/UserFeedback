"""supplychain —— 软件供应链安装介质条款准入审核库。

公开 API 见 ``audit_media`` 与 :class:`AuditModel`。
"""

from .audit import (
    AuditResult,
    ConflictItem,
    NoticeEntry,
    PackageNotices,
    TermChoice,
    audit_media,
)
from .model import AuditModel, ModelError
from .solver import NoSolution

__all__ = [
    "audit_media",
    "AuditModel",
    "AuditResult",
    "ConflictItem",
    "NoticeEntry",
    "PackageNotices",
    "TermChoice",
    "ModelError",
    "NoSolution",
]
