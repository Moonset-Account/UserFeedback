"""独立性校验库的异常类型。"""

from __future__ import annotations


class WitnessIndependenceError(Exception):
    """本库所有异常的公共基类。"""


class DuplicateTicketError(WitnessIndependenceError):
    """票号重复。"""


class OverlappingBindingError(WitnessIndependenceError):
    """同一条绑定在重叠时间段内指向了不同目标。"""


class ControlCycleError(WitnessIndependenceError):
    """控制关系（含接管边）存在环，无法定义控制域闭包。"""


class UnresolvedTicketError(WitnessIndependenceError):
    """票据在指定时点无法解析出完整的人员/设备/控制域信息。"""


class InvalidRequirementError(WitnessIndependenceError):
    """岗位门槛参数非法（如负数）。"""
