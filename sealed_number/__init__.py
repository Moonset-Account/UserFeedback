"""机械字轮封存流水号取证核对器（公开 API 入口）。"""

from .checker import (
    CheckResult,
    Impression,
    InconsistentRecordError,
    InvalidInputError,
    Replacement,
    Wheel,
    advance,
    analyze,
    simulate,
    step,
)

__all__ = [
    "Wheel",
    "Impression",
    "Replacement",
    "CheckResult",
    "InvalidInputError",
    "InconsistentRecordError",
    "analyze",
    "step",
    "advance",
    "simulate",
]
