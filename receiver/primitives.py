"""单向摘要链与消息认证标签所用的密码原语（纯标准库实现）。

约定
----
* 摘要链：``K_{i-1} = H(K_i)``，承诺 ``C = K_0``（链首密钥的摘要形象）。
  校验某时隙密钥 ``K_i``：从 ``K_i`` 连续摘要 i 次应得到 ``C``。
* MAC 密钥：``M_i = H(b"mac-key" || K_i)``，避免把链密钥本身直接当 MAC 密钥。
* 标签：``HMAC-SHA256``，覆盖规范化后的附加认证数据（AAD）。

只提供防御性校验所需的构造，不包含任何攻击/规避载荷。
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Iterable

DIGEST_SIZE = 32


def digest(data: bytes) -> bytes:
    """单次 SHA-256 摘要。"""
    return hashlib.sha256(data).digest()


def chain_step(key: bytes) -> bytes:
    """链上前推一格：``K_{i-1} = H(K_i)``。"""
    return hashlib.sha256(b"chain-step" + key).digest()


def derive_commitment(head_key: bytes, chain_length: int) -> bytes:
    """由链尾（最高时隙）密钥得到承诺。

    链上时隙为 0..n-1，承诺即链首密钥形象 ``C = K_0``，因此由
    ``K_{n-1}`` 前推 ``n-1`` 次。校验任意 K_s 时前推 s 次即得 C。
    """
    if chain_length <= 0:
        raise ValueError("chain_length 必须为正整数")
    key = head_key
    for _ in range(chain_length - 1):
        key = chain_step(key)
    return key


def verify_chain_key(key: bytes, slot: int, commitment: bytes) -> bool:
    """校验 ``key`` 是否为承诺 ``commitment`` 下第 ``slot`` 个时隙的链密钥。

    成功条件：前推 ``slot`` 次后与承诺逐字节相等。
    """
    if slot < 0 or not isinstance(slot, int):
        return False
    probe = key
    for _ in range(slot):
        probe = chain_step(probe)
    return hmac.compare_digest(probe, commitment)


def mac_key(slot_key: bytes) -> bytes:
    """由时隙链密钥派生该时隙的 MAC 密钥。"""
    return hashlib.sha256(b"mac-key" + slot_key).digest()


def canonical_aad(parts: Iterable[object]) -> bytes:
    """把 AAD 各字段规范化为确定性字节串。

    整数用大端 8 字节定长编码，字节串以 4 字节长度前缀，杜绝字段歧义。
    """
    out = bytearray()
    for part in parts:
        if isinstance(part, bool):  # bool 必须先于 int 判断
            chunk = b"\x01" if part else b"\x00"
        elif isinstance(part, int):
            chunk = part.to_bytes(8, "big", signed=True)
        elif isinstance(part, bytes):
            chunk = part
        elif isinstance(part, str):
            chunk = part.encode("utf-8")
        else:
            raise TypeError(f"不支持的 AAD 字段类型: {type(part)!r}")
        out.extend(len(chunk).to_bytes(4, "big"))
        out.extend(chunk)
    return bytes(out)


def mac_tag(mac_key_bytes: bytes, aad: bytes) -> bytes:
    """对规范化 AAD 计算 HMAC-SHA256 标签。"""
    return hmac.new(mac_key_bytes, aad, hashlib.sha256).hexdigest()


def tag_matches(tag: str, mac_key_bytes: bytes, aad: bytes) -> bool:
    """常量时间比较标签。"""
    if not isinstance(tag, str):
        return False
    return hmac.compare_digest(tag, mac_tag(mac_key_bytes, aad))
