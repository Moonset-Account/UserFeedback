"""离线身份设备的带噪测量凭证开封模块。

方案概述（模糊承诺 / 辅助串结构）：

* 登记：调用方提供二进制生成矩阵 G（k 行 n 列）、秘密消息 m（k 位）、
  随机盐 salt 和定长测量位串 b（n 位）。用消息对应码字 c = m·G 与测量
  逐位异或得到辅助串 w = c XOR b。登记端只持久保存：
  辅助串 w、盐 salt、参数版本 params_version，以及绑定账户 account 与
  登记世代 generation 的消息校验摘要 digest。秘密消息与原测量不落地。

* 验证：新测量允许存在错位（比特翻转）和被标记为未知（None）的位。
  在全部 2^k 个合法消息中，按"已知位上的差异数 <= max_known_diff"
  搜索候选，再用登记摘要逐一确认。仅当**恰好一个**消息同时通过
  距离判据与摘要确认时，才签发该账户本轮（round_no）成功回执。

* 回执只携带账户、世代、参数版本、轮次与回执标识，不含恢复出的消息，
  也不含任何测量数据；重新登记（世代递增）后，旧世代回执即失效。

消息位数上限为 14（样例核对规模），保证穷举搜索有界。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from typing import Optional, Sequence

#: 消息位串允许的最大长度（题面样例核对规模上限）。
MAX_MESSAGE_BITS = 14

#: 测量位串中"未知位"的标记值。
UNKNOWN = None

_DIGEST_DOMAIN = b"fuzzy-unseal/digest/v1"
_RECEIPT_DOMAIN = b"fuzzy-unseal/receipt/v1"


@dataclass(frozen=True)
class EnrollmentRecord:
    """登记端持久化的全部内容（不含秘密消息与原测量）。"""

    account: str
    generation: int
    params_version: str
    salt: bytes
    helper: tuple[int, ...]  # 辅助串 w = 码字 XOR 登记测量
    digest: str  # 绑定账户与登记世代的消息校验摘要（hex）
    message_len: int  # k
    code_len: int  # n


@dataclass(frozen=True)
class Receipt:
    """验证成功回执。对调用方隐藏恢复出的消息与原测量。"""

    account: str
    generation: int
    params_version: str
    round_no: int
    receipt_id: str


def _validate_generator(generator: Sequence[Sequence[int]]) -> tuple[int, int]:
    if not generator:
        raise ValueError("生成矩阵不能为空")
    k = len(generator)
    n = len(generator[0])
    if n == 0:
        raise ValueError("生成矩阵不能有空行")
    if k > MAX_MESSAGE_BITS:
        raise ValueError(f"消息位数超过上限 {MAX_MESSAGE_BITS}")
    for row in generator:
        if len(row) != n:
            raise ValueError("生成矩阵各行长度不一致")
        for bit in row:
            if bit not in (0, 1):
                raise ValueError("生成矩阵只接受二进制位 0/1")
    return k, n


def _as_bits(bits: Sequence[int], expected_len: int, name: str) -> tuple[int, ...]:
    out = tuple(bits)
    if len(out) != expected_len:
        raise ValueError(f"{name} 长度应为 {expected_len}，实际 {len(out)}")
    for bit in out:
        if bit not in (0, 1):
            raise ValueError(f"{name} 只接受二进制位 0/1")
    return out


def encode(message_bits: Sequence[int], generator: Sequence[Sequence[int]]) -> list[int]:
    """用生成矩阵计算消息对应的二进制码字 c = m·G (mod 2)。"""
    k, n = _validate_generator(generator)
    m = _as_bits(message_bits, k, "message_bits")
    codeword = []
    for j in range(n):
        acc = 0
        for i in range(k):
            acc ^= m[i] & generator[i][j]
        codeword.append(acc)
    return codeword


def _message_digest(
    params_version: str,
    account: str,
    generation: int,
    salt: bytes,
    message_bits: Sequence[int],
) -> str:
    h = hashlib.sha256()
    h.update(_DIGEST_DOMAIN)
    h.update(b"|")
    h.update(params_version.encode("utf-8"))
    h.update(b"|")
    h.update(account.encode("utf-8"))
    h.update(b"|")
    h.update(str(generation).encode("ascii"))
    h.update(b"|")
    h.update(bytes(salt))
    h.update(b"|")
    h.update(bytes(message_bits))
    return h.hexdigest()


def _receipt_id(record: EnrollmentRecord, round_no: int) -> str:
    h = hashlib.sha256()
    h.update(_RECEIPT_DOMAIN)
    h.update(b"|")
    h.update(record.params_version.encode("utf-8"))
    h.update(b"|")
    h.update(record.account.encode("utf-8"))
    h.update(b"|")
    h.update(str(record.generation).encode("ascii"))
    h.update(b"|")
    h.update(str(round_no).encode("ascii"))
    h.update(b"|")
    h.update(bytes(record.salt))
    h.update(b"|")
    h.update(record.digest.encode("ascii"))
    return h.hexdigest()


def enroll(
    account: str,
    message_bits: Sequence[int],
    measurement_bits: Sequence[int],
    generator: Sequence[Sequence[int]],
    *,
    salt: Optional[bytes] = None,
    params_version: str = "v1",
    generation: int = 1,
) -> EnrollmentRecord:
    """登记：生成并返回只含辅助串、盐、参数版本与校验摘要的记录。

    秘密消息与登记测量在函数返回后即应被调用方丢弃，本模块不予保存。
    """
    if not account:
        raise ValueError("账户名不能为空")
    if generation < 1:
        raise ValueError("登记世代必须为正整数")
    k, n = _validate_generator(generator)
    m = _as_bits(message_bits, k, "message_bits")
    b = _as_bits(measurement_bits, n, "measurement_bits")
    if salt is None:
        salt = secrets.token_bytes(16)
    salt = bytes(salt)
    if not salt:
        raise ValueError("盐不能为空")
    codeword = encode(m, generator)
    helper = tuple(c ^ bit for c, bit in zip(codeword, b))
    digest = _message_digest(params_version, account, generation, salt, m)
    return EnrollmentRecord(
        account=account,
        generation=generation,
        params_version=params_version,
        salt=salt,
        helper=helper,
        digest=digest,
        message_len=k,
        code_len=n,
    )


def _distance_candidates(
    record: EnrollmentRecord,
    measurement: Sequence[Optional[int]],
    generator: Sequence[Sequence[int]],
    max_known_diff: int,
) -> list[int]:
    """返回已知位差异数不超过 max_known_diff 的候选消息（整数形式）。

    内部辅助函数，供验证与测试核对"最近码字不唯一"情形使用。
    """
    k, n = record.message_len, record.code_len
    known_positions = [i for i, bit in enumerate(measurement) if bit in (0, 1)]
    candidates: list[int] = []
    for m_int in range(1 << k):
        m_bits = [(m_int >> (k - 1 - i)) & 1 for i in range(k)]
        codeword = encode(m_bits, generator)
        diff = 0
        for i in known_positions:
            if (record.helper[i] ^ codeword[i]) != measurement[i]:
                diff += 1
                if diff > max_known_diff:
                    break
        if diff <= max_known_diff:
            candidates.append(m_int)
    return candidates


def verify(
    record: EnrollmentRecord,
    measurement: Sequence[Optional[int]],
    generator: Sequence[Sequence[int]],
    *,
    max_known_diff: int,
    min_known_bits: int,
    round_no: int,
) -> Optional[Receipt]:
    """验证：搜索合法消息并用登记摘要确认，唯一通过才签发回执。

    measurement 中取值 None 的位视为未知位，不参与差异计数。
    已知位少于 min_known_bits 视为测量不足，直接拒绝。
    成功时返回 Receipt；任何歧异、不足或不匹配均返回 None。
    """
    k, n = _validate_generator(generator)
    if k != record.message_len or n != record.code_len:
        raise ValueError("生成矩阵与登记记录的参数不一致")
    if max_known_diff < 0:
        raise ValueError("max_known_diff 不能为负")
    if min_known_bits < 0:
        raise ValueError("min_known_bits 不能为负")
    if round_no < 1:
        raise ValueError("轮次必须为正整数")
    meas = tuple(measurement)
    if len(meas) != n:
        raise ValueError(f"测量长度应为 {n}，实际 {len(meas)}")
    for bit in meas:
        if bit not in (0, 1, None):
            raise ValueError("测量位只接受 0/1 或 None（未知）")

    known_positions = [i for i, bit in enumerate(meas) if bit in (0, 1)]
    if len(known_positions) < min_known_bits:
        return None  # 测量不足

    confirmed: list[int] = []
    for m_int in _distance_candidates(record, meas, generator, max_known_diff):
        m_bits = [(m_int >> (k - 1 - i)) & 1 for i in range(k)]
        digest = _message_digest(
            record.params_version, record.account, record.generation, record.salt, m_bits
        )
        if digest == record.digest:
            confirmed.append(m_int)

    if len(confirmed) != 1:
        return None  # 零个或多个消息同时过关，均不签发
    return Receipt(
        account=record.account,
        generation=record.generation,
        params_version=record.params_version,
        round_no=round_no,
        receipt_id=_receipt_id(record, round_no),
    )


def validate_receipt(record: EnrollmentRecord, receipt: Receipt) -> bool:
    """核对回执是否属于该登记记录（账户、世代、参数版本均须一致）。

    重新登记（世代递增、换盐）后，旧世代签发的迟到回执判定为无效。
    """
    if receipt.account != record.account:
        return False
    if receipt.generation != record.generation:
        return False
    if receipt.params_version != record.params_version:
        return False
    return receipt.receipt_id == _receipt_id(record, receipt.round_no)
