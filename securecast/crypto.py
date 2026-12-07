"""帧认证与块级 HMAC 原语（HMAC-SHA256，纯标准库）。

认证对象使用确定性的规范字节编码（:func:`canonical_frame_bytes`），
并以域分隔前缀避免帧标签与块 HMAC 之间的用途混淆：

* 帧标签 = HMAC(frame_key, b"SCF1|frame-v1" || 规范帧字节)
* 块 HMAC = HMAC(block_key, b"SCF1|block-v1" || 定长块字节)

标签比对统一走 :func:`hmac.compare_digest`，避免计时侧信道。
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Iterable, Sequence

FRAME_DOMAIN = b"SCF1|frame-v1"
BLOCK_DOMAIN = b"SCF1|block-v1"

FRAME_TYPE_DATA = 0
FRAME_TYPE_XOR = 1


def _length_prefixed(value: bytes) -> bytes:
    """返回 8 字节大端长度前缀 + 原始字节的编码。"""

    return len(value).to_bytes(8, "big") + value


def canonical_frame_bytes(
    frame_type: int,
    seq: int,
    indices: Sequence[int],
    payload: bytes,
) -> bytes:
    """帧的规范字节编码，标签的计算与核验都基于该编码。

    布局：版本(1) | 类型(1) | 序号(8) | 成员数(4) | 每个成员 4 字节大端
    | 载荷长度(8) | 载荷。

    DATA 帧的 ``indices`` 固定为单元素 ``[块序号]``；XOR 帧的
    ``indices`` 为参与异或的块序号列表（顺序在构造时确定）。
    """

    if not isinstance(seq, int) or seq < 0:
        raise ValueError("seq 必须为非负整数")
    if not isinstance(frame_type, int) or frame_type not in (
        FRAME_TYPE_DATA,
        FRAME_TYPE_XOR,
    ):
        raise ValueError("frame_type 非法")
    if not indices:
        raise ValueError("indices 不能为空")
    if any(not isinstance(i, int) or i < 0 for i in indices):
        raise ValueError("indices 必须为非负整数")
    if not isinstance(payload, bytes):
        raise TypeError("payload 必须为 bytes")

    parts = [
        b"\x01",
        frame_type.to_bytes(1, "big"),
        seq.to_bytes(8, "big"),
        len(indices).to_bytes(4, "big"),
        b"".join(i.to_bytes(4, "big") for i in indices),
        _length_prefixed(payload),
    ]
    return b"".join(parts)


def compute_frame_tag(
    frame_key: bytes,
    frame_type: int,
    seq: int,
    indices: Sequence[int],
    payload: bytes,
) -> bytes:
    """计算帧的 HMAC-SHA256 认证标签。"""

    msg = FRAME_DOMAIN + canonical_frame_bytes(frame_type, seq, indices, payload)
    return hmac.new(frame_key, msg, hashlib.sha256).digest()


def verify_frame_tag(
    frame_key: bytes,
    frame_type: int,
    seq: int,
    indices: Sequence[int],
    payload: bytes,
    tag: bytes,
) -> bool:
    """恒定时间比对帧标签；任何输入异常都视为核验失败。"""

    try:
        expected = compute_frame_tag(frame_key, frame_type, seq, indices, payload)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(expected, tag)


def compute_block_hmac(block_key: bytes, block: bytes) -> bytes:
    """计算明文块的 HMAC-SHA256（消息清单中给出的期望值）。"""

    return hmac.new(block_key, BLOCK_DOMAIN + block, hashlib.sha256).digest()


def verify_block_hmac(block_key: bytes, block: bytes, expected: bytes) -> bool:
    """块级校验：恢复值的 HMAC 必须与清单一致。"""

    actual = compute_block_hmac(block_key, block)
    return hmac.compare_digest(actual, expected)


def xor_blocks(blocks: Iterable[bytes]) -> bytes:
    """对若干等长块逐字节异或；空序列或长度不一致时抛错。"""

    blocks = list(blocks)
    if not blocks:
        raise ValueError("xor_blocks 至少需要一个块")
    size = len(blocks[0])
    if any(len(b) != size for b in blocks):
        raise ValueError("参与异或的块长度必须一致")
    result = bytearray(size)
    for block in blocks:
        for i, byte in enumerate(block):
            result[i] ^= byte
    return bytes(result)
