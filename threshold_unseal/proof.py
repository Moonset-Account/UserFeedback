"""等离散对数（DLEQ / Chaum-Pedersen）两阶段证明与笔录。

证明关系
========
保管员 i 持有份额标量 s_i，公开承诺 C_i = g^{s_i}，局部解密
d_i = c1^{s_i}。DLEQ 证明向审计方确认：(g, C_i) 与 (c1, d_i) 两对
群元素具有**同一个**离散对数 s_i，即局部解密确实出自被承诺的份额，
而份额本身不泄露。

两阶段流程
==========
1. 第一阶段（双方交换承诺，互相无法预知后续值）：
   - 审计方选私有随机数 e0，先发送承诺 u = g^{e0}；
   - 保管员收到 u 后选随机数 k，发送 (a, b) = (g^k, c1^k)。
2. 第二阶段（挑战与应答）：
   - 挑战 e 由案件编号、密文 (c1, c2)、保管员的 (C_i, d_i, a, b)
     与审计方承诺 u 经哈希派生（见 :func:`derive_challenge`）；
   - 保管员计算 z = k + e*s_i mod q 并公开 e0；
   - 审计方复核 u == g^{e0}（承诺打开）、e == H(...)（挑战绑定），
     以及 g^z == a*C_i^e、c1^z == b*d_i^e（等离散对数关系）。

挑战绑定
========
案件编号、密文与双方承诺值中的任意一项被替换，重算出的挑战都会与
笔录不一致，从而拒绝错案笔录（跨案件/跨密文重放证明）。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .elgamal import Ciphertext
from .group import GroupParams, hash_to_scalar
from .sharing import Share


@dataclass(frozen=True)
class Transcript:
    """两阶段挑战笔录。

    Attributes:
        case_id: 案件编号，挑战绑定的上下文之一。
        c1: 密文第一分量（DLEQ 的第二个基）。
        c2: 密文第二分量，仅参与挑战绑定，不参与代数验证。
        commitment: 公开份额承诺 C_i = g^{s_i}。
        partial: 局部解密 d_i = c1^{s_i}。
        a: 保管员第一阶段承诺 a = g^k。
        b: 保管员第一阶段承诺 b = c1^k。
        verifier_u: 审计方第一阶段承诺 u = g^{e0}。
        verifier_nonce: 审计方在第二阶段公开的私有随机数 e0。
        challenge: 第二阶段挑战 e = H(案件, 密文, 双方承诺)。
        response: 第二阶段应答 z = k + e*s_i mod q。
    """

    case_id: str
    c1: int
    c2: int
    commitment: int
    partial: int
    a: int
    b: int
    verifier_u: int
    verifier_nonce: int
    challenge: int
    response: int


def verifier_commitment(group: GroupParams) -> tuple[int, int]:
    """审计方第一阶段：生成私有随机数 e0 与承诺 u = g^e0。

    返回 (u, e0)。承诺 u 先交给保管员，e0 在第二阶段才公开，
    保证保管员构造 (a, b) 时无法预知审计方的私有随机数。
    """
    e0 = secrets.randbelow(group.q - 1) + 1
    u = pow(group.g, e0, group.p)
    return u, e0


def derive_challenge(group: GroupParams, transcript: Transcript) -> int:
    """按笔录字段重新派生挑战。

    绑定内容：案件编号、密文 (c1, c2)、保管员承诺与局部解密 (C_i, d_i)、
    保管员第一阶段承诺 (a, b)、审计方承诺 u。字段全部做长度前缀编码。
    审计方私有随机数 e0 不参与挑战哈希——它只用于证明 u 的打开。
    """
    return hash_to_scalar(
        group.q,
        transcript.case_id,
        transcript.c1,
        transcript.c2,
        transcript.commitment,
        transcript.partial,
        transcript.a,
        transcript.b,
        transcript.verifier_u,
    )


def build_transcript(
    group: GroupParams,
    case_id: str,
    ciphertext: Ciphertext,
    share: Share,
    commitment: int,
    partial: int,
    verifier_u: int,
    verifier_nonce: int,
) -> Transcript:
    """保管员侧：在审计方承诺 u 之上构造完整两阶段笔录。

    内部抽样 k 计算 (a, b)，再按案件/密文/双方承诺派生挑战 e，
    最后计算应答 z = k + e*s_i mod q。
    """
    p, q, g = group.p, group.q, group.g
    if not group.is_scalar(verifier_nonce) or verifier_nonce == 0:
        raise ValueError("verifier nonce must be a non-zero element of Z_q")
    if not group.in_subgroup(verifier_u):
        raise ValueError("verifier commitment u is outside the subgroup")
    k = secrets.randbelow(q - 1) + 1
    a = pow(g, k, p)
    b = pow(ciphertext.c1, k, p)

    staged = Transcript(
        case_id=case_id,
        c1=ciphertext.c1,
        c2=ciphertext.c2,
        commitment=commitment,
        partial=partial,
        a=a,
        b=b,
        verifier_u=verifier_u,
        verifier_nonce=verifier_nonce,
        challenge=0,  # 占位，下一步派生
        response=0,
    )
    challenge = derive_challenge(group, staged)
    if challenge == 0:
        # 概率约 1/q，重新抽样 k 即可，拒绝零挑战以保持非退化。
        return build_transcript(
            group,
            case_id,
            ciphertext,
            share,
            commitment,
            partial,
            verifier_u,
            verifier_nonce,
        )
    z = (k + challenge * share.s) % q
    return Transcript(
        case_id=case_id,
        c1=ciphertext.c1,
        c2=ciphertext.c2,
        commitment=commitment,
        partial=partial,
        a=a,
        b=b,
        verifier_u=verifier_u,
        verifier_nonce=verifier_nonce,
        challenge=challenge,
        response=z,
    )


def verify_dleq(group: GroupParams, transcript: Transcript) -> bool:
    """复核 DLEQ 证明的完整两阶段关系。

    依次检查：
      1. 审计方承诺打开：g^{e0} == u；
      2. 挑战绑定：按案件/密文/双方承诺重算的 e 与笔录一致；
      3. 等离散对数两等式：
         g^z == a * C^e (mod p)
         c1^z == b * d^e (mod p)。

    群成员归属与案件上下文由 :mod:`threshold_unseal.unseal` 统一前置检查。
    """
    p = group.p
    # 非法标量直接判定不成立（pow 本身容忍任意整数，但语义上必须先拒绝）。
    if not (
        group.is_scalar(transcript.challenge)
        and group.is_scalar(transcript.response)
        and group.is_scalar(transcript.verifier_nonce)
    ):
        return False
    # 1. 承诺打开。
    if pow(group.g, transcript.verifier_nonce, p) != transcript.verifier_u:
        return False
    # 2. 挑战绑定。
    if derive_challenge(group, transcript) != transcript.challenge:
        return False
    # 3. 代数关系。
    e, z = transcript.challenge, transcript.response
    if pow(group.g, z, p) != (transcript.a * pow(transcript.commitment, e, p)) % p:
        return False
    if pow(transcript.c1, z, p) != (transcript.b * pow(transcript.partial, e, p)) % p:
        return False
    return True
