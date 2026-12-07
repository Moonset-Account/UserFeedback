"""接收库的数据模型（均为不可变值对象）。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import FrozenSet, Tuple


@dataclass(frozen=True)
class Frame:
    """一条线路上收到的帧。

    ``line`` 仅用于来源追踪，不参与标签计算；两路帧在接收端统一处理。

    DATA 帧：``frame_type=0``，``indices=(块序号,)``，``payload`` 为明文块。
    XOR 帧：``frame_type=1``，``indices`` 为参与异或的块序号，
    ``payload`` 为这些块（按 indices 顺序）逐字节异或的结果。
    """

    frame_type: int
    seq: int
    indices: Tuple[int, ...]
    payload: bytes
    tag: bytes
    line: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.payload, bytes):
            object.__setattr__(self, "payload", bytes(self.payload))
        if not isinstance(self.tag, bytes):
            object.__setattr__(self, "tag", bytes(self.tag))
        object.__setattr__(self, "indices", tuple(self.indices))
        if not self.indices:
            raise ValueError("帧的 indices 不能为空")
        if self.seq < 0:
            raise ValueError("帧序号必须非负")
        if any(i < 0 for i in self.indices):
            raise ValueError("块序号必须非负")


@dataclass(frozen=True)
class Manifest:
    """消息清单：块数、块大小与各明文块的 HMAC 期望值。"""

    block_count: int
    block_size: int
    block_hmacs: Tuple[bytes, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "block_hmacs", tuple(self.block_hmacs))
        if self.block_count <= 0:
            raise ValueError("block_count 必须为正整数")
        if self.block_size <= 0:
            raise ValueError("block_size 必须为正整数")
        if len(self.block_hmacs) != self.block_count:
            raise ValueError("block_hmacs 数量必须等于 block_count")


class TaintReason(str, Enum):
    """已发布块被标记污染的原因。"""

    EQUIVOCATION = "equivocation"
    """发布所依赖的帧发生同序号双版本冲突。"""

    BLOCK_HMAC_FAILED = "block_hmac_failed"
    """系统重建后该块的再推导值未通过块级 HMAC。"""

    UNDETERMINED = "undetermined_after_conflict"
    """冲突隔离相关帧后，该块已无法被剩余等式唯一确定。"""


@dataclass(frozen=True)
class PublishedBlock:
    """通过块级校验、交给阅读端的块。

    ``tainted`` 为 True 时表示发布后发现其依据存在问题（冲突或再校验
    失败），阅读端应将其视为不可信；``taint_reasons`` 给出具体原因。
    ``dependencies`` 是该块历次 RREF 最简主元行认证依据（帧序号）的
    累积并集，用于判断冲突帧是否影响该块。
    """

    index: int
    data: bytes
    dependencies: FrozenSet[int]
    tainted: bool = False
    taint_reasons: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ConflictRecord:
    """同序号出现两个均通过帧认证但内容不同版本的冲突依据。"""

    seq: int
    first: Frame
    second: Frame

    @property
    def frames(self) -> Tuple[Frame, Frame]:
        return self.first, self.second


@dataclass(frozen=True)
class IngestResult:
    """单次 :meth:`Receiver.ingest_frame` 的处理结果。"""

    accepted: bool
    status: str
    detail: str = ""

    # 状态常量
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    BAD_TAG = "bad_tag"
    EQUIVOCATION = "equivocation"
    INVALID_FRAME = "invalid_frame"
    CONTRADICTION = "contradiction"
