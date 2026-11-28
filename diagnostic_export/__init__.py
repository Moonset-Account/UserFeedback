"""诊断包导出模块公开 API。"""

from .events import (
    BatchReference,
    BoardRegistration,
    BoardReplacement,
    Nameplate,
    parse_event,
)
from .module import CorrectionResult, CorrectionStatus, DiagnosticExportModule

__all__ = [
    "BatchReference",
    "BoardRegistration",
    "BoardReplacement",
    "CorrectionResult",
    "CorrectionStatus",
    "DiagnosticExportModule",
    "Nameplate",
    "parse_event",
]
