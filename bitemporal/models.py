"""输入 / 输出数据模型。

车位区间统一采用半开整数区间 ``[lo, hi)``，日期区间采用半开日期区间
``[valid_from, valid_to)``；``valid_to`` 缺省表示至今开放。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

#: 开放区间的末端哨兵，远晚于任何真实业务日期。
INF_DATE = date(9999, 12, 31)


# ---------------------------------------------------------------------------
# 输入声明
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Declaration:
    """单条声明的公共字段。

    :param owner: 归属方（收费主体 / 排名 / 路段名）。
    :param lo: 车位编号下界（含）。
    :param hi: 车位编号上界（不含）。
    :param valid_from: 实际生效日（含）。
    :param valid_to: 生效截止日（不含）；``None`` 表示至今。
    :param reason: 更正原因或登记备注。
    """

    owner: str
    lo: int
    hi: int
    valid_from: date
    valid_to: Optional[date] = None
    reason: str = ""

    @property
    def end(self) -> date:
        """生效截止日，开放区间归一化为 :data:`INF_DATE`。"""
        return self.valid_to if self.valid_to is not None else INF_DATE


@dataclass(frozen=True)
class Register(Declaration):
    """初次登记：把一段车位在生效区间内登记给某归属方。"""


@dataclass(frozen=True)
class Rename(Declaration):
    """整排改名：把区间内既有归属整体替换为新归属方。"""


@dataclass(frozen=True)
class Correct(Declaration):
    """追溯更正：把过去（或当前）某段编号重新归属，并要求保留来源。"""


@dataclass(frozen=True)
class Split(Declaration):
    """拆分声明：把一段车位按给定切分点拆成多段，归属方可各自指定。

    切分后的新归属依次为 :attr:`new_owners`，长度必须等于切分后段数
    （即 ``len(split_at) + 1``）；只给一个归属时表示各段归属相同。
    """

    split_at: tuple[int, ...] = ()
    new_owners: tuple[str, ...] = ()


@dataclass(frozen=True)
class Merge(Declaration):
    """合并声明：把相邻若干段在生效区间内合并为同一归属方。"""


@dataclass(frozen=True)
class Submission:
    """一次提交：含实际生效日说明与一个有序提交序号。

    提交序号由存储层在接收时分配，输入时留 0 即可；序号单调递增，
    也就是查询层可见的提交高水位。
    """

    declarations: tuple[Declaration, ...]
    seq: int = 0
    note: str = ""


@dataclass(frozen=True)
class RejectedSubmission:
    """被整笔拒绝的提交回执（测试与审计用）。"""

    reason: str
    declarations: tuple[Declaration, ...]


# ---------------------------------------------------------------------------
# 输出模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """某观察时点下，一段车位在某个业务日期的归属条目。"""

    lo: int
    hi: int
    owner: str
    valid_from: date
    valid_to: Optional[date]
    reason: str
    kind: str
    source_ids: tuple[int, ...]
    version_id: int


@dataclass(frozen=True)
class AsOfResult:
    """双时点查询结果。

    :param hwm: 本次查询使用的提交高水位。
    :param business_date: 本次查询使用的业务日期。
    :param entries: 该时点可见的全部归属片段，按车位编号升序、互不重叠。
    """

    hwm: int
    business_date: date
    entries: tuple[Entry, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Explanation:
    """一条账单（单个车位、单个业务日期）在两个观察时点的归属对比说明。"""

    spot: int
    business_date: date
    old_hwm: int
    new_hwm: int
    old_owner: Optional[str]
    new_owner: Optional[str]
    changed: bool
    reasons: tuple[str, ...]
    narrative: str
