"""测试公共设施：本地合成群参数、门限场景构造与篡改辅助。

全部数据在进程内离线合成，不接触任何真实账户、设备或外部系统。
"""

from __future__ import annotations

import context  # noqa: F401  登记工作区根路径，支持 python3 -I 运行
import secrets
from dataclasses import dataclass, replace

from threshold_unseal import (
    Ciphertext,
    GroupParams,
    HolderPacket,
    deal_shares,
    encrypt,
)
from threshold_unseal.elgamal import partial_decryption
from threshold_unseal.proof import build_transcript, verifier_commitment


def _is_prime(n: int) -> bool:
    """确定性 Miller-Rabin（对小整数足够，测试群参数仅数百位）。"""
    if n < 2:
        return False
    small_primes = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
    for r in small_primes:
        if n % r == 0:
            return n == r
    d = n - 1
    s = 0
    while d % 2 == 0:
        s += 1
        d //= 2
    # 对 n < 3.3e24，这组基底即可给出确定性结论。
    for a in (2, 3, 5, 7, 11, 13, 17):
        if a >= n:
            continue
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def find_safe_prime(start: int = 257) -> tuple[int, int]:
    """从 start 起搜索第一个安全素数 p（p 与 q=(p-1)/2 均为素数）。"""
    candidate = start if start % 2 == 1 else start + 1
    while True:
        if _is_prime(candidate) and _is_prime((candidate - 1) // 2):
            return candidate, (candidate - 1) // 2
        candidate += 2


_CACHED_GROUP: GroupParams | None = None


def make_group() -> GroupParams:
    """返回进程内缓存的小规模安全素数子群参数。"""
    global _CACHED_GROUP
    if _CACHED_GROUP is None:
        p, q = find_safe_prime()
        # g=4=2^2 恒为二次剩余；q 为素数且 g != 1，故其阶恰为 q。
        g = pow(2, 2, p)
        _CACHED_GROUP = GroupParams(p=p, q=q, g=g)
    return _CACHED_GROUP


def out_of_subgroup_element(group: GroupParams) -> int:
    """找一个不属于阶 q 子群的 Z_p^* 元素（合成的群外元素）。"""
    for x in range(2, group.p):
        if not group.in_subgroup(x):
            return x
    raise RuntimeError("no out-of-subgroup element found")


@dataclass
class TestSetup:
    """一次完整的合成门限解封场景。"""

    group: GroupParams
    case_id: str
    threshold: int
    secret: int
    shares: list
    commitments: list[int]
    public_key: int
    message: int
    ciphertext: Ciphertext
    coordinates: list[int]

    def make_packet(
        self,
        index: int,
        *,
        case_id: str | None = None,
        ciphertext: Ciphertext | None = None,
        share=None,
        commitment: int | None = None,
        holder_id=None,
    ) -> HolderPacket:
        """为第 index 个保管员构造带合法两阶段笔录的解封包。"""
        group = self.group
        share = self.shares[index] if share is None else share
        commitment = self.commitments[index] if commitment is None else commitment
        ciphertext = self.ciphertext if ciphertext is None else ciphertext
        case_id = self.case_id if case_id is None else case_id
        partial = partial_decryption(group, ciphertext, share)
        u, e0 = verifier_commitment(group)
        transcript = build_transcript(
            group,
            case_id,
            ciphertext,
            share,
            commitment,
            partial,
            u,
            e0,
        )
        return HolderPacket(
            holder_id=holder_id if holder_id is not None else f"keeper-{index + 1}",
            coordinate=share.x,
            commitment=commitment,
            partial=partial,
            transcript=transcript,
        )

    def make_all_packets(self) -> list[HolderPacket]:
        return [self.make_packet(i) for i in range(len(self.shares))]


def fresh_setup(
    threshold: int = 3,
    n: int = 5,
    *,
    case_id: str = "CASE-001",
    message: int | None = None,
    secret: int | None = None,
) -> TestSetup:
    """合成一个 t-of-n 门限场景，默认 3-of-5。"""
    if n < threshold:
        raise ValueError("n must be >= threshold")
    group = make_group()
    coordinates = list(range(1, n + 1))
    secret_value, shares, commitments = deal_shares(
        group, threshold, coordinates, secret
    )
    public_key = pow(group.g, secret_value, group.p)
    if message is None:
        # 随机子群元素作为消息：g 的随机次幂。
        message = pow(group.g, 1 + secrets.randbelow(group.q - 1), group.p)
    ciphertext = encrypt(group, public_key, message)
    return TestSetup(
        group=group,
        case_id=case_id,
        threshold=threshold,
        secret=secret_value,
        shares=shares,
        commitments=commitments,
        public_key=public_key,
        message=message,
        ciphertext=ciphertext,
        coordinates=coordinates,
    )


def tamper(packet: HolderPacket, **changes) -> HolderPacket:
    """替换解封包或其笔录中的字段（frozen dataclass 安全拷贝）。"""
    transcript_changes = {
        key: changes.pop(key) for key in list(changes) if hasattr(packet.transcript, key)
    }
    new_packet = replace(packet, **changes) if changes else packet
    if transcript_changes:
        new_packet = replace(
            new_packet, transcript=replace(packet.transcript, **transcript_changes)
        )
    return new_packet
