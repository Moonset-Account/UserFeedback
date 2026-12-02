"""出证页面与其确定性线格式。

一页证明绑定：本页版本根、原始查询范围、本页实际覆盖的切片
``(lower, lower_inclusive, upper, upper_inclusive)``、命中行、剪枝证明树，
以及可选续读凭据。切片端点可以是无界，方便首页/末页/空页统一表达。
"""

from __future__ import annotations

from dataclasses import dataclass

from .encoding import (
    FRAME_PAGE,
    ByteReader,
    frame,
    u32,
    u64,
)
from .keys import CompositeKey, KeyRange
from .proof import (
    ProofNode,
    WireRow,
    decode_proof,
    encode_proof,
)
from .token import ContinuationToken


@dataclass(frozen=True)
class Slice:
    """本页证明实际覆盖的键切片（端点可空表示无界）。"""

    lower: CompositeKey | None
    upper: CompositeKey | None
    lower_inclusive: bool
    upper_inclusive: bool

    def contains(self, key: CompositeKey) -> bool:
        if self.lower is not None:
            if self.lower_inclusive:
                if key < self.lower:
                    return False
            elif key <= self.lower:
                return False
        if self.upper is not None:
            if self.upper_inclusive:
                if self.upper < key:
                    return False
            elif key >= self.upper:
                return False
        return True

    def is_open_above(self) -> bool:
        return self.upper is None

    def encode(self) -> bytes:
        flags = 0
        if self.lower is not None:
            flags |= 0x1
            if self.lower_inclusive:
                flags |= 0x2
        if self.upper is not None:
            flags |= 0x4
            if self.upper_inclusive:
                flags |= 0x8
        out = bytes([flags])
        if self.lower is not None:
            out += self.lower.encode()
        if self.upper is not None:
            out += self.upper.encode()
        return out

    @classmethod
    def decode(cls, reader: ByteReader) -> "Slice":
        flags = reader.read_u8()
        lower = CompositeKey.decode(reader) if flags & 0x1 else None
        upper = CompositeKey.decode(reader) if flags & 0x4 else None
        return cls(
            lower=lower,
            upper=upper,
            lower_inclusive=bool(flags & 0x2),
            upper_inclusive=bool(flags & 0x8),
        )


@dataclass(frozen=True)
class Page:
    version: int
    root: bytes
    query: KeyRange
    slice_: Slice
    rows: tuple[WireRow, ...]
    proof: ProofNode | None  # 空树时为 None
    empty_tree: bool
    page_index: int
    tree_min: CompositeKey | None  # 整树最小键（空树为 None），由根认证
    tree_max: CompositeKey | None  # 整树最大键（空树为 None），由根认证
    continuation: ContinuationToken | None  # 非末页才有

    def to_wire(self, mac_key: bytes) -> bytes:
        flags = 0
        if self.continuation is not None:
            flags |= 0x1
        if self.empty_tree:
            flags |= 0x2
        out = bytes([FRAME_PAGE, flags])
        out += u64(self.version)
        out += frame(self.root)
        out += self.query.encode()
        out += self.slice_.encode()
        out += u32(self.page_index)
        # 整树端点：空树不写；非空树两个键都写（自带长度帧）。
        if not self.empty_tree:
            out += self.tree_min.encode()
            out += self.tree_max.encode()
        out += u32(len(self.rows))
        for row in self.rows:
            out += row.key.encode()
            out += frame(row.payload_blob)
            out += frame(row.leaf_digest)
        if not self.empty_tree:
            out += encode_proof(self.proof)
        if self.continuation is not None:
            out += self.continuation.to_wire(mac_key)
        return frame(out)

    @classmethod
    def from_wire(cls, wire: bytes, mac_key: bytes) -> "Page":
        try:
            outer = ByteReader(wire)
            body = outer.read_frame()
            if not outer.at_end():
                raise ValueError("页面存在多余尾部字节")
            reader = ByteReader(body)
            frame_tag = reader.read_u8()
            if frame_tag != FRAME_PAGE:
                raise ValueError("页面帧标签错误")
            flags = reader.read_u8()
            version = reader.read_u64()
            root = reader.read_frame()
            query = KeyRange.decode(reader)
            slice_ = Slice.decode(reader)
            page_index = reader.read_u32()
            empty_tree = bool(flags & 0x2)
            if empty_tree:
                tree_min = None
                tree_max = None
            else:
                tree_min = CompositeKey.decode(reader)
                tree_max = CompositeKey.decode(reader)
            n_rows = reader.read_u32()
            rows: list[WireRow] = []
            for _ in range(n_rows):
                key = CompositeKey.decode(reader)
                blob = reader.read_frame()
                leaf_digest = reader.read_frame()
                rows.append(WireRow(key, blob, leaf_digest))
            proof = None if empty_tree else decode_proof(reader)
            continuation = None
            if flags & 0x1:
                continuation = ContinuationToken.from_wire(reader, mac_key)
            if not reader.at_end():
                raise ValueError("页面主体存在多余字节")
        except (ValueError, IndexError, UnicodeDecodeError) as exc:
            from .errors import VerificationError

            raise VerificationError(f"页面线格式无法解析: {exc}") from exc
        return cls(
            version=version,
            root=root,
            query=query,
            slice_=slice_,
            rows=tuple(rows),
            proof=proof,
            empty_tree=empty_tree,
            page_index=page_index,
            tree_min=tree_min,
            tree_max=tree_max,
            continuation=continuation,
        )
