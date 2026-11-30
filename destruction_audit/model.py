"""销毁证明核对领域模型：对象谱系、切片组合、跨库复制与处置回执。

时间戳均为可比较的整数（单调时钟/逻辑时钟刻度），坐标一律采用
半开区间 [start, end)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple


class DispositionType(str, Enum):
    """处置类型：物理抹除与逻辑断开引用是两种不同的处置。"""

    PHYSICAL_ERASE = "physical_erase"
    DISCONNECT_REFERENCE = "disconnect_reference"


class ProofStatus(str, Enum):
    """单个对象的核对结论。"""

    PROVEN = "proven"
    PENDING = "pending"


class GapReason(str, Enum):
    """尚待处理区间的原因分类。"""

    NO_RECEIPT = "no_receipt"
    ONLY_DISCONNECT = "only_disconnect"


@dataclass(frozen=True)
class Block:
    """去重块的逻辑描述。length 为块字节数。"""

    block_id: str
    length: int

    def __post_init__(self) -> None:
        if not self.block_id:
            raise ValueError("block_id 不能为空")
        if self.length <= 0:
            raise ValueError(f"块长度必须为正: {self.block_id}")


@dataclass(frozen=True)
class SliceEntry:
    """对象版本切片映射中的一项：对象 [obj_start, obj_end) 由块
    [block_start, block_end) 支撑，长度必须一致。"""

    object_start: int
    object_end: int
    block_id: str
    block_start: int
    block_end: int

    @property
    def length(self) -> int:
        return self.object_end - self.object_start

    def __post_init__(self) -> None:
        if self.object_start < 0 or self.object_end <= self.object_start:
            raise ValueError(f"非法对象切片区间: {self}")
        if self.block_start < 0 or self.block_end <= self.block_start:
            raise ValueError(f"非法块切片区间: {self}")
        if self.object_end - self.object_start != self.block_end - self.block_start:
            raise ValueError(f"对象区间与块区间长度不一致: {self}")


@dataclass(frozen=True)
class ObjectVersion:
    """对象的一个历史版本。version_no 越大越新。

    native_copy_id 指明该版本原生所在的资料库；跨库复制产生的副本不另建
    版本登记，而由 Replication 在目的库生成物理块实例。
    """

    object_id: str
    version_no: int
    size: int
    slices: Tuple[SliceEntry, ...]
    created_at: int
    native_copy_id: str

    def __post_init__(self) -> None:
        if not self.object_id:
            raise ValueError("object_id 不能为空")
        if self.version_no < 0:
            raise ValueError("version_no 不能为负")
        if self.size <= 0:
            raise ValueError(f"对象大小必须为正: {self.object_id}")
        if self.created_at < 0:
            raise ValueError("created_at 不能为负")
        if not self.native_copy_id:
            raise ValueError("native_copy_id 不能为空")
        # 切片必须恰好、无重叠地铺满 [0, size)
        ordered = sorted(self.slices, key=lambda s: s.object_start)
        cursor = 0
        for entry in ordered:
            if entry.object_start != cursor:
                raise ValueError(
                    f"对象 {self.object_id} v{self.version_no} 切片不连续或重叠: {entry}"
                )
            if entry.object_end > self.size:
                raise ValueError(f"对象 {self.object_id} 切片超出 size={self.size}: {entry}")
            cursor = entry.object_end
        if cursor != self.size:
            raise ValueError(
                f"对象 {self.object_id} v{self.version_no} 切片未铺满 [0, {self.size})"
            )


@dataclass(frozen=True)
class Replication:
    """一次跨库复制：从 source_copy_id 读取 source_object_id 的某个
    历史版本 source_version_no，写入 dest_copy_id 的 dest_object_id。

    completed_at 为 None 表示复制仍在处理中；否则为完成时刻。
    ranges 描述本次复制实际搬运的目的端字节区间（半开）。
    """

    replication_id: str
    source_copy_id: str
    source_object_id: str
    source_version_no: int
    dest_copy_id: str
    dest_object_id: str
    ranges: Tuple[Tuple[int, int], ...]
    completed_at: Optional[int]

    def __post_init__(self) -> None:
        if not self.replication_id:
            raise ValueError("replication_id 不能为空")
        if self.completed_at is not None and self.completed_at < 0:
            raise ValueError("completed_at 不能为负")
        if not self.ranges:
            raise ValueError(f"复制 {self.replication_id} 至少包含一个字节区间")


@dataclass(frozen=True)
class Receipt:
    """处置回执及其生效范围。

    物理抹除回执按 (copy_id, block_id, block_range) 定位物理块实例；
    断开引用回执按 object_id 的对象字节区间定位，block_id 必须为空。
    effective_at 是回执本身的生效时间，与到达/处理次序无关。
    batch_id 为处理批次标识，仅作留痕。
    """

    receipt_id: str
    disposition: DispositionType
    effective_at: int
    start: int
    end: int
    copy_id: Optional[str] = None
    block_id: Optional[str] = None
    object_id: Optional[str] = None
    batch_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.receipt_id:
            raise ValueError("receipt_id 不能为空")
        if self.effective_at < 0:
            raise ValueError("effective_at 不能为负")
        if self.start < 0 or self.end <= self.start:
            raise ValueError(f"回执生效范围非法: {self.receipt_id}")
        if self.disposition is DispositionType.PHYSICAL_ERASE:
            if not self.copy_id or not self.block_id:
                raise ValueError(
                    f"物理抹除回执 {self.receipt_id} 必须指定 copy_id 与 block_id"
                )
            if self.object_id is not None:
                raise ValueError(
                    f"物理抹除回执 {self.receipt_id} 不应携带 object_id"
                )
        else:  # DISCONNECT_REFERENCE
            if not self.object_id:
                raise ValueError(
                    f"断开引用回执 {self.receipt_id} 必须指定 object_id"
                )
            if self.copy_id is not None or self.block_id is not None:
                raise ValueError(
                    f"断开引用回执 {self.receipt_id} 不应指定 copy_id/block_id"
                )


@dataclass(frozen=True)
class Copy:
    """资料库（存储库）登记。"""

    copy_id: str

    def __post_init__(self) -> None:
        if not self.copy_id:
            raise ValueError("copy_id 不能为空")


@dataclass(frozen=True)
class Provenance:
    """某段字节的副本来源。

    origin 取值：
    - "native"：对象原生库中的副本；
    - "replication"：已完成跨库复制落地的副本；
    - "in_flight"：复制仍在处理中，目的端副本尚未存在，present_at 为 None。
    """

    copy_id: str
    present_at: Optional[int]
    origin: str
    replication_id: Optional[str] = None
    source_copy_id: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "copy_id": self.copy_id,
            "present_at": self.present_at,
            "origin": self.origin,
            "replication_id": self.replication_id,
            "source_copy_id": self.source_copy_id,
        }


@dataclass(frozen=True)
class PendingGap:
    """尚待处理的对象字节区间及其副本来源/原因。"""

    start: int
    end: int
    reason: GapReason
    provenance: Provenance

    def to_dict(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "reason": self.reason.value,
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class InFlightReplication:
    """处理中（尚未完成）的复制对当前对象字节的影响。

    这些字节将来会在 dest_copy_id 落地，源端即使已收到完整销毁回执，
    目的端副本仍需自己的处置证明。
    """

    replication_id: str
    source_copy_id: str
    dest_copy_id: str
    source_version_no: int
    ranges: Tuple[Tuple[int, int], ...]

    def to_dict(self) -> dict:
        return {
            "replication_id": self.replication_id,
            "source_copy_id": self.source_copy_id,
            "dest_copy_id": self.dest_copy_id,
            "source_version_no": self.source_version_no,
            "ranges": list(self.ranges),
        }


@dataclass(frozen=True)
class ObjectProofResult:
    """单个对象（现行版本）的销毁证明核对结果。"""

    object_id: str
    head_version_no: int
    status: ProofStatus
    size: int
    proven_at: Optional[int] = None
    pending_gaps: Tuple[PendingGap, ...] = field(default_factory=tuple)
    in_flight: Tuple[InFlightReplication, ...] = field(default_factory=tuple)
    warnings: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "object_id": self.object_id,
            "head_version_no": self.head_version_no,
            "status": self.status.value,
            "size": self.size,
            "proven_at": self.proven_at,
            "pending_gaps": [gap.to_dict() for gap in self.pending_gaps],
            "in_flight": [item.to_dict() for item in self.in_flight],
            "warnings": list(self.warnings),
        }
