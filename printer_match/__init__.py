"""热敏小票走纸匹配库。

保全包里保存了每台热敏打印机在一次打印会话中的走纸电机累计步数以及
每次打点行号；现场只留下一张残缺小票，能辨认若干对标记行之间的纸面
距离。本包沿步数积分还原每个打点在纸面上的物理位置，在给定的每步位移
区间内找出所有能同时解释标记顺序与标记间距的打印会话及行对应。

只用 Python 标准库，全部使用合成数据离线运行，不接触任何真实设备。
"""

from .model import (
    DistanceConstraint,
    Marker,
    PrintEvent,
    PrintSession,
    ReceiptEvidence,
)
from .matcher import (
    Assignment,
    ConstraintCheck,
    MatchResult,
    SessionMatch,
    match_evidence,
    match_session,
)
from .loader import load_package
from .verification import all_records_pass, verify_match, verify_result

__all__ = [
    "PrintEvent",
    "PrintSession",
    "Marker",
    "DistanceConstraint",
    "ReceiptEvidence",
    "Assignment",
    "ConstraintCheck",
    "SessionMatch",
    "MatchResult",
    "match_session",
    "match_evidence",
    "load_package",
    "verify_match",
    "verify_result",
    "all_records_pass",
]
