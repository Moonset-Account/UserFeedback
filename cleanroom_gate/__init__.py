"""发布准入库（clean-room release admission gate）。

只使用 Python 标准库，在小素数有限域上做线性信息泄露判定。
公开 API 见 :class:`cleanroom_gate.gate.ReleaseGate` 与
:mod:`cleanroom_gate.models` 中的数据类。
"""

from .models import (
    GateInput,
    LinEqn,
    Measurement,
    MergeGroup,
    ProtectedCombo,
)
from .gate import ReleaseGate, GateResult, GroupReport, ComboVerdict, Witness

__all__ = [
    "ReleaseGate",
    "GateInput",
    "GateResult",
    "GroupReport",
    "ComboVerdict",
    "Witness",
    "LinEqn",
    "Measurement",
    "MergeGroup",
    "ProtectedCombo",
]
