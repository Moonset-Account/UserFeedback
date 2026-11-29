"""双时点车位归属映射模块。

两个时间轴：

* 业务时间（valid time）：车位编号归属实际生效的日期区间；
* 提交时间（transaction time）：声明进入收费库的顺序，以提交序号（高水位）表示。

查询时同时给出业务日期与可看到的提交高水位；历史高水位永远看到该水位
当时对应的归属，后续追溯更正不会改写旧水位的查询结果。
"""

from .models import (
    INF_DATE,
    AsOfResult,
    Correct,
    Declaration,
    Merge,
    Entry,
    Explanation,
    Register,
    Rename,
    RejectedSubmission,
    Split,
    Submission,
)
from .store import BitemporalStore
from .errors import (
    BitemporalError,
    InvalidBoundaryError,
    NoTargetError,
    OverlapError,
)

__all__ = [
    "INF_DATE",
    "AsOfResult",
    "BitemporalError",
    "BitemporalStore",
    "Correct",
    "Declaration",
    "Entry",
    "Explanation",
    "InvalidBoundaryError",
    "Merge",
    "NoTargetError",
    "OverlapError",
    "Register",
    "RejectedSubmission",
    "Rename",
    "Split",
    "Submission",
]
