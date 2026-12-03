"""内部取证核定库。

围绕同一组事件，综合硬性设备先后记录与按记录介质归组的来源陈述，
枚举全部可行时序，核定事件的必然发生 / 必然未发生 / 未定状态，
并列出仍可能不可靠的来源组。

公开入口：
    Statement / exactly_one / at_least_k_before / order_pair
    SourceGroup
    Case
    AnalysisResult
    状态常量 OK / HYPOTHESIS_CONFLICT / EVIDENCE_CONTRADICTION
"""

from .core import (
    AnalysisResult,
    Case,
    ForensicsError,
    SourceGroup,
    Statement,
    at_least_k_before,
    exactly_one,
    order_pair,
    OK,
    HYPOTHESIS_CONFLICT,
    EVIDENCE_CONTRADICTION,
    EXACTLY_ONE,
    AT_LEAST_K_BEFORE,
    ORDER_PAIR,
)

__all__ = [
    "AnalysisResult",
    "Case",
    "ForensicsError",
    "SourceGroup",
    "Statement",
    "at_least_k_before",
    "exactly_one",
    "order_pair",
    "OK",
    "HYPOTHESIS_CONFLICT",
    "EVIDENCE_CONTRADICTION",
    "EXACTLY_ONE",
    "AT_LEAST_K_BEFORE",
    "ORDER_PAIR",
]
