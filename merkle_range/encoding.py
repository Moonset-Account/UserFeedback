"""确定性字节编码原语。

所有哈希前映像都带**域分离标签**与**长度前缀**，使不同字段、不同节点
类型的字节边界无法被混淆（例如长度不同的两个业务键无法拼接成相同字节串）。

整数使用大端无符号定长编码；变长字段统一使用 ``u32 长度 || 字节`` 帧。
"""

from __future__ import annotations

import hashlib

# 域分离标签：每种前映像各占一个域，杜绝跨类型碰撞。
TAG_EMPTY = b"MRv1-empty"
TAG_LEAF = b"MRv1-leaf"
TAG_NODE = b"MRv1-node"
TAG_TOKEN = b"MRv1-continuation-token"
TAG_SEAL = b"MRv1-root-seal"
# 证明线格式中的节点类型标签。
PROOF_TAG_LEAF_IN = 0x01
PROOF_TAG_LEAF_OUT = 0x02
PROOF_TAG_FOLDED = 0x03
PROOF_TAG_NODE = 0x04
# 线帧标签。
FRAME_PAGE = 0x10
FRAME_TOKEN = 0x11
FRAME_SEAL = 0x12


def u32(value: int) -> bytes:
    """32 位无符号大端整数。"""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("u32 只接受整数")
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"u32 越界: {value}")
    return value.to_bytes(4, "big")


def u64(value: int) -> bytes:
    """64 位无符号大端整数。"""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("u64 只接受整数")
    if not 0 <= value <= 0xFFFFFFFFFFFFFFFF:
        raise ValueError(f"u64 越界: {value}")
    return value.to_bytes(8, "big")


def frame(data: bytes) -> bytes:
    """长度前缀帧：``u32(len) || data``，用于分隔变长字段。"""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("frame 只接受字节串")
    return u32(len(data)) + bytes(data)


def tagged(*parts: bytes, tag: bytes) -> bytes:
    """组装域分离前映像：``tag || 各字段帧``。"""
    out = frame(tag)
    for part in parts:
        out += frame(part)
    return out


def digest(preimage: bytes) -> bytes:
    """SHA-256 摘要。"""
    return hashlib.sha256(preimage).digest()


def canonical_payload(payload: dict) -> bytes:
    """行正文字段的确定性编码。

    只支持 JSON 风格的标量 / 列表 / 字典，键按字典序递归排序，
    每个值带类型标签，保证不同类型（如 ``1`` 与 ``"1"``）编码不同。
    浮点数 NaN/Infinity 被拒绝，因为它们没有稳定的文本表示。
    """
    return frame(_encode_canonical(payload))


def _encode_canonical(value: object) -> bytes:
    if value is None:
        return b"N"
    if isinstance(value, bool):
        return b"b" + (b"1" if value else b"0")
    if isinstance(value, int):
        return b"i" + frame(str(value).encode("utf-8"))
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("有效负载不允许 NaN 或无穷大浮点")
        return b"f" + frame(repr(value).encode("utf-8"))
    if isinstance(value, str):
        return b"s" + frame(value.encode("utf-8"))
    if isinstance(value, bytes):
        return b"x" + frame(value)
    if isinstance(value, list):
        out = b"l" + u32(len(value))
        for item in value:
            out += frame(_encode_canonical(item))
        return out
    if isinstance(value, dict):
        out = b"d" + u32(len(value))
        for key in sorted(value):
            if not isinstance(key, str):
                raise TypeError("有效负载字典键必须是字符串")
            out += frame(key.encode("utf-8"))
            out += frame(_encode_canonical(value[key]))
        return out
    raise TypeError(f"无法规范化编码的类型: {type(value)!r}")


class ByteReader:
    """严格的线格式读取器：越界即抛 ``ValueError``，不静默截断。"""

    def __init__(self, data: bytes):
        self._data = bytes(data)
        self._pos = 0

    def remaining(self) -> int:
        return len(self._data) - self._pos

    def read(self, n: int) -> bytes:
        if n < 0 or self._pos + n > len(self._data):
            raise ValueError("线格式截断：字节不足")
        chunk = self._data[self._pos:self._pos + n]
        self._pos += n
        return chunk

    def read_u8(self) -> int:
        return self.read(1)[0]

    def read_u32(self) -> int:
        return int.from_bytes(self.read(4), "big")

    def read_u64(self) -> int:
        return int.from_bytes(self.read(8), "big")

    def read_frame(self) -> bytes:
        n = self.read_u32()
        return self.read(n)

    def at_end(self) -> bool:
        return self._pos == len(self._data)
