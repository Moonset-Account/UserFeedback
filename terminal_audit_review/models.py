"""离线复核的输入/输出领域模型。

约定：
- 所有签名对象都假定已在上游验签通过，本库不再验签；
- ``digest`` 是分区摘要锚点（摘要值由上游计算，本库只做相等比较）；
- 计数器为非负整数，合法区间为 ``[0, counter_max]``；
- 同盘内的顺序由 ``partition_seq``（分区单调序号）决定，计数器只用于
  判断正常回绕/重置与计数缺失。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple


class GapKind(str, Enum):
    """相邻两个观测之间缺口的最终定性。"""

    CONTINUOUS = "continuous"
    """无缺口：同盘连续或在最大值处的正常回绕。"""

    NORMAL_WRAP = "normal_wrap"
    """无缺口：同盘在 ``counter == counter_max`` 后回到 0 的正常回绕。"""

    APPROVED_REPLACEMENT = "approved_replacement"
    """已核准换盘：跨盘重置，双签明确绑定重置前后两段身份。"""

    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    """证据不足：存在观测缺口但没有满足全部绑定条件的双人维护记录。"""

    DEFINITE_LOSS = "definite_loss"
    """确定计数缺失：同盘出现回绕规则之外的倒退、跳号或摘要锚点断裂。"""


# 三类需要留存服务器重点处置的缺口（题面三类判断）。
OPEN_GAP_KINDS = frozenset(
    {
        GapKind.INSUFFICIENT_EVIDENCE,
        GapKind.APPROVED_REPLACEMENT,
        GapKind.DEFINITE_LOSS,
    }
)

_GAP_LABELS_ZH = {
    GapKind.CONTINUOUS: "无缺口（连续）",
    GapKind.NORMAL_WRAP: "无缺口（正常回绕）",
    GapKind.APPROVED_REPLACEMENT: "已核准换盘",
    GapKind.INSUFFICIENT_EVIDENCE: "证据不足",
    GapKind.DEFINITE_LOSS: "确定计数缺失",
}


def gap_label(kind: GapKind) -> str:
    """返回缺口类型的中文说明。"""

    return _GAP_LABELS_ZH[kind]


@dataclass(frozen=True)
class TailSignature:
    """被换分区（或正常运行分区）的尾签。

    :param disk_id: 出具尾签时所在盘的身份标识。
    :param partition_seq: 该盘内单调递增的分区序号，决定同盘先后顺序。
    :param counter: 尾签时刻的硬件计数器值。
    :param digest: 本分区的摘要锚点；换盘时由首签的
        ``old_tail_digest`` 明确引用。
    :param prev_digest: 上一分区摘要锚点（首分区为 ``None``），
        用于同盘摘要链连续性判断。
    :param collection_ids: 同一尾签的一次或多次采集标识，
        重复采集应得到完全一致的签名内容。
    """

    disk_id: str
    partition_seq: int
    counter: int
    digest: str
    prev_digest: Optional[str] = None
    collection_ids: Tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.disk_id, str) or not self.disk_id:
            raise ValueError("disk_id 必须是非空字符串")
        if not isinstance(self.digest, str) or not self.digest:
            raise ValueError("digest 必须是非空字符串")
        if self.partition_seq < 0:
            raise ValueError("partition_seq 不能为负")
        if self.counter < 0:
            raise ValueError("counter 不能为负")
        if self.prev_digest is not None and not isinstance(self.prev_digest, str):
            raise ValueError("prev_digest 必须为字符串或 None")
        # dataclass(frozen=True) 下规整 collection_ids。
        object.__setattr__(
            self,
            "collection_ids",
            tuple(self.collection_ids) if self.collection_ids else (),
        )


@dataclass(frozen=True)
class HeadSignature:
    """替换盘的首签（换盘后新盘的第一条观测）。

    :param new_disk_id: 替换盘身份标识。
    :param counter: 新盘首个硬件计数器值；换盘导致硬件计数从零开始，
        因此合规首签该值必须为 0。
    :param anchor_digest: 新盘自身首分区的摘要锚点。
    :param old_tail_digest: 明确引用的被替换盘尾签摘要，
        是双签绑定"重置前身份"的锚点。
    :param old_disk_id: 首签声明的重置前盘身份，必须与尾签盘一致。
    :param maintenance_event_id: 绑定的双人维护记录编号。
    :param collection_ids: 同一首签的一次或多次采集标识。
    """

    new_disk_id: str
    counter: int
    anchor_digest: str
    old_tail_digest: str
    old_disk_id: str
    maintenance_event_id: str
    collection_ids: Tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        for name in (
            "new_disk_id",
            "anchor_digest",
            "old_tail_digest",
            "old_disk_id",
            "maintenance_event_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} 必须是非空字符串")
        if self.counter < 0:
            raise ValueError("counter 不能为负")
        object.__setattr__(
            self,
            "collection_ids",
            tuple(self.collection_ids) if self.collection_ids else (),
        )


@dataclass(frozen=True)
class MaintenanceRecord:
    """双人维护记录（核准换盘的人工证据）。"""

    event_id: str
    old_disk_id: str
    new_disk_id: str
    old_tail_digest: str
    new_head_digest: str
    signer_a: str
    signer_b: str
    retroactive: bool = False

    def __post_init__(self) -> None:
        for name in (
            "event_id",
            "old_disk_id",
            "new_disk_id",
            "old_tail_digest",
            "new_head_digest",
            "signer_a",
            "signer_b",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} 必须是非空字符串")
        if self.signer_a == self.signer_b:
            raise ValueError("双人维护记录必须由两个不同的维护人签署")
        if self.old_disk_id == self.new_disk_id:
            raise ValueError("换盘记录的新旧盘身份不能相同")


@dataclass(frozen=True)
class ReviewInput:
    """一次离线复核的全部输入证据。"""

    tails: Tuple[TailSignature, ...]
    heads: Tuple[HeadSignature, ...]
    maintenance_records: Tuple[MaintenanceRecord, ...]
    counter_max: int

    def __post_init__(self) -> None:
        if not isinstance(self.counter_max, int) or self.counter_max < 1:
            raise ValueError("counter_max 必须是不小于 1 的整数")
        object.__setattr__(self, "tails", tuple(self.tails))
        object.__setattr__(self, "heads", tuple(self.heads))
        object.__setattr__(
            self, "maintenance_records", tuple(self.maintenance_records)
        )


@dataclass(frozen=True)
class Gap:
    """两个相邻观测节点之间的缺口定性。"""

    predecessor_id: str
    successor_id: str
    kind: GapKind
    reason: str
    maintenance_event_id: Optional[str] = None
    retroactive: bool = False

    @property
    def is_open(self) -> bool:
        """是否属于题面要求的三类需要处置的缺口。"""

        return self.kind in OPEN_GAP_KINDS


@dataclass(frozen=True)
class Finding:
    """不直接构成链上缺口、但需要留存的辅助证据问题。"""

    code: str
    message: str
    related_id: Optional[str] = None


@dataclass(frozen=True)
class Chain:
    """一条由现有证据支持的连续链（含链上每一步的缺口定性）。"""

    chain_id: str
    node_ids: Tuple[str, ...]
    gap_ids: Tuple[str, ...]
    open_gap_ids: Tuple[str, ...]

    @property
    def has_open_gap(self) -> bool:
        return bool(self.open_gap_ids)


@dataclass(frozen=True)
class ReviewResult:
    """一次离线复核的全部输出。

    :param chains: 从每个根节点出发的各条连续链（分叉各自成链）。
    :param gaps: 去重后的全部相邻观测缺口定性，按边唯一。
    :param findings: 不构成链上缺口、但需留存的辅助证据问题。
    :param node_ids: 去重后的全部观测节点标识。
    """

    chains: Tuple[Chain, ...]
    gaps: Tuple[Gap, ...]
    findings: Tuple[Finding, ...]
    node_ids: Tuple[str, ...]

    @property
    def open_gaps(self) -> Tuple[Gap, ...]:
        """题面要求重点处置的三类缺口。"""

        return tuple(gap for gap in self.gaps if gap.is_open)
