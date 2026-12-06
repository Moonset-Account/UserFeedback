"""小规模素数阶子群上的门限解封复核库。

公开 API 概览
=============

群与编码
--------
- :class:`GroupParams`            素数阶子群参数 (p, q, g)
- :func:`hash_to_scalar`          域分离的长度前缀哈希，输出模 q 标量

Shamir 份额
-----------
- :class:`Share`                  保管员的秘密份额 (坐标 x, 份额值 s)
- :func:`deal_shares`             可信分发：t-of-n 份额 + 每人公开承诺
- :func:`lagrange_coefficient`    零点插值系数

ElGamal 密文
------------
- :class:`Ciphertext`             (c1, c2) 群元素对
- :func:`encrypt` / :func:`decrypt_message`

两阶段笔录与 DLEQ 证明
----------------------
- :class:`Transcript`             两阶段挑战笔录
- :func:`verifier_commitment`     第一阶段：审计方生成承诺/随机串
- :func:`build_transcript`        保管员侧：生成证明并组装完整笔录
- :func:`verify_dleq`             复核：等离散对数证明校验
- :func:`derive_challenge`        复核：重新派生挑战并比对笔录

门限解封复核
------------
- :class:`HolderPacket`           一名保管员提交的解封包
- :class:`ShareVerdict`           单份复核结论（合格/原因列表）
- :class:`UnsealResult`           整体复核结果
- :func:`review_unseal`           入口：逐份复核 + 达标插值恢复

拒绝原因常量见 :data:`REASONS`。
"""

from .group import GroupParams, hash_to_scalar
from .sharing import Share, deal_shares, lagrange_coefficient
from .elgamal import Ciphertext, decrypt_message, encrypt, recover_shared_secret
from .proof import (
    Transcript,
    build_transcript,
    derive_challenge,
    verifier_commitment,
    verify_dleq,
)
from .unseal import (
    REASONS,
    HolderPacket,
    ShareVerdict,
    UnsealResult,
    review_unseal,
)

__all__ = [
    "GroupParams",
    "hash_to_scalar",
    "Share",
    "deal_shares",
    "lagrange_coefficient",
    "Ciphertext",
    "encrypt",
    "decrypt_message",
    "recover_shared_secret",
    "Transcript",
    "verifier_commitment",
    "build_transcript",
    "verify_dleq",
    "derive_challenge",
    "HolderPacket",
    "ShareVerdict",
    "UnsealResult",
    "review_unseal",
    "REASONS",
]
