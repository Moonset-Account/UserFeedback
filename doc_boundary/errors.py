"""文书边界模块的异常类型。"""

from __future__ import annotations


class BoundaryError(Exception):
    """模块内所有异常的基类。"""


class ValidationError(BoundaryError):
    """输入未通过结构性校验（非法区间、未知编号、文本不一致等）。"""


class AccessDeniedError(BoundaryError):
    """审核方无权访问所请求的片段或披露。"""


class UnknownAnchorError(BoundaryError):
    """外部锚点对该审核方的本次披露未知（含冒用其他审核方锚点）。"""
