"""顶层兼容入口：``import admission`` 即可使用准入库公开 API。

所有实现位于 :mod:`median_gate` 包；此模块仅做再导出，方便以
``admission.evaluate(...)`` / ``admission.DataRoom(...)`` 形式调用。
"""

from __future__ import annotations

from median_gate import (  # noqa: F401
    AdmissionGate,
    DataRoom,
    Decision,
    Domain,
    LockInfo,
    MedianGateError,
    MedianQuery,
    Status,
    admit,
    evaluate,
    possible_sets,
    lower_median_index,
)

__all__ = [
    "AdmissionGate",
    "DataRoom",
    "Decision",
    "Domain",
    "LockInfo",
    "MedianGateError",
    "MedianQuery",
    "Status",
    "admit",
    "evaluate",
    "possible_sets",
    "lower_median_index",
]
