"""复合业务键与查询区间。

叶子按 ``(业务键 UTF-8 字典序, 稳定行号)`` 排序，两者共同构成复合键，
因此同一业务键的多行也有全局唯一、稳定的全序。
"""

from __future__ import annotations

from dataclasses import dataclass

from .encoding import ByteReader, frame, u64


@dataclass(frozen=True)
class CompositeKey:
    """复合键：业务键 + 稳定行号。"""

    business_key: str
    row_number: int

    def __post_init__(self) -> None:
        if not isinstance(self.business_key, str):
            raise TypeError("business_key 必须是字符串")
        if not isinstance(self.row_number, int) or isinstance(self.row_number, bool):
            raise TypeError("row_number 必须是整数")
        if self.row_number < 0:
            raise ValueError("row_number 不能为负")
        # 编码前先确认业务键可编码，避免延迟到哈希阶段才报错。
        self.business_key.encode("utf-8")

    def __lt__(self, other: "CompositeKey") -> bool:
        if not isinstance(other, CompositeKey):
            return NotImplemented
        bk = self.business_key.encode("utf-8")
        obk = other.business_key.encode("utf-8")
        if bk != obk:
            return bk < obk
        return self.row_number < other.row_number

    def __le__(self, other: "CompositeKey") -> bool:
        if not isinstance(other, CompositeKey):
            return NotImplemented
        return self == other or self < other

    def encode(self) -> bytes:
        # 业务键带长度帧、行号固定 8 字节，两个字段边界不会粘连。
        return frame(self.business_key.encode("utf-8")) + u64(self.row_number)

    @classmethod
    def decode(cls, reader: ByteReader) -> "CompositeKey":
        bk = reader.read_frame().decode("utf-8")
        row = reader.read_u64()
        return cls(bk, row)


@dataclass(frozen=True)
class KeyRange:
    """半开/闭均可的键区间；端点为 ``None`` 表示该侧无界。"""

    lower: CompositeKey | None = None
    upper: CompositeKey | None = None
    lower_inclusive: bool = True
    upper_inclusive: bool = True

    def __post_init__(self) -> None:
        if self.lower is not None and not isinstance(self.lower, CompositeKey):
            raise TypeError("lower 必须是 CompositeKey 或 None")
        if self.upper is not None and not isinstance(self.upper, CompositeKey):
            raise TypeError("upper 必须是 CompositeKey 或 None")
        if self.lower is not None and self.upper is not None:
            if self.upper < self.lower:
                raise ValueError("区间上界小于下界")
            # 同端点但任一侧开区间即为空区间；contains() 会自然判空，
            # 无需额外标记。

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

    def overlaps(self, lo: CompositeKey, hi: CompositeKey) -> bool:
        """闭区间 ``[lo, hi]``（子树承诺范围）是否与本区间有交集。"""
        # 子树整体在下界之下。
        if self.lower is not None:
            if self.lower_inclusive:
                if hi < self.lower:
                    return False
            elif hi <= self.lower:
                return False
        # 子树整体在上界之上。
        if self.upper is not None:
            if self.upper_inclusive:
                if self.upper < lo:
                    return False
            elif self.upper <= lo:
                return False
        return True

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
    def decode(cls, reader: ByteReader) -> "KeyRange":
        flags = reader.read_u8()
        lower = CompositeKey.decode(reader) if flags & 0x1 else None
        upper = CompositeKey.decode(reader) if flags & 0x4 else None
        return cls(
            lower=lower,
            upper=upper,
            lower_inclusive=bool(flags & 0x2),
            upper_inclusive=bool(flags & 0x8),
        )
