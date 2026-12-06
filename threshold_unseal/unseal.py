"""门限解封复核入口：逐份校验、原因标注、达标插值恢复。

复核策略
========
对每份保管员解封包依次做：

1. 坐标合法性：必须是 Z_q 中的非零标量；
2. 群成员归属：承诺 C_i、局部解密 d_i、笔录中的 (a, b, u) 以及
   密文分量都必须落在阶为 q 的子群内（拒绝群外元素）；
3. 笔录上下文：案件编号、c1、c2 必须与本次解封请求一致（拒绝错案笔录）；
4. 挑战绑定：重算 :func:`derive_challenge` 并与笔录中的挑战比对；
5. DLEQ 代数验证：等离散对数两等式成立。

坐标冲突（多名保管员使用同一非零坐标）作为跨包检查，标注到所有
涉及冲突的包上。单份无效只影响该包：其余合格份额达到门限 t 时，
仍然恢复同一消息，并在 ``used_indexes`` 中列出实际使用的包编号。
"""

from __future__ import annotations

from dataclasses import dataclass

from .elgamal import Ciphertext, decrypt_message
from .group import GroupParams
from .proof import Transcript, derive_challenge, verify_dleq
from .sharing import lagrange_coefficient


class REASONS:
    """单份解封包无效的原因常量。"""

    BAD_COORDINATE = "bad_coordinate"
    """坐标不是 Z_q 中的非零元素（含零坐标）。"""

    ELEMENT_OUT_OF_SUBGROUP = "element_out_of_subgroup"
    """承诺、局部解密或笔录承诺值中存在群外元素。"""

    WRONG_CASE = "wrong_case"
    """笔录案件编号或密文分量与本次解封请求不一致（错案笔录）。"""

    TRANSCRIPT_MISMATCH = "transcript_mismatch"
    """笔录内的承诺/局部解密与封面包自带字段不一致（笔录张冠李戴）。"""

    CHALLENGE_MISMATCH = "challenge_mismatch"
    """按案件/密文/双方承诺重算的挑战与笔录挑战不一致。"""

    INVALID_DLEQ = "invalid_dleq"
    """等离散对数代数验证失败。"""

    COORDINATE_CONFLICT = "coordinate_conflict"
    """与其他解封包使用了相同的份额坐标。"""

    BELOW_THRESHOLD = "below_threshold"
    """整体失败原因：合格份额不足门限 t。"""

    PUBLIC_KEY_MISMATCH = "public_key_mismatch"
    """整体失败原因：承诺插值导出的公钥与案件登记公钥不一致。"""


@dataclass(frozen=True)
class HolderPacket:
    """一名保管员提交的解封包。

    Attributes:
        holder_id: 保管员标识（编号或字符串，仅用于结果回显）。
        coordinate: 份额坐标 x_i。
        commitment: 公开承诺 C_i = g^{s_i}。
        partial: 局部解密 d_i = c1^{s_i}。
        transcript: 两阶段挑战笔录。
    """

    holder_id: object
    coordinate: int
    commitment: int
    partial: int
    transcript: Transcript


@dataclass(frozen=True)
class ShareVerdict:
    """单份解封包的复核结论。"""

    index: int
    holder_id: object
    coordinate: int
    valid: bool
    reasons: tuple[str, ...] = ()

    @property
    def reason(self) -> str | None:
        """第一个无效原因；合格时为 None。"""
        return self.reasons[0] if self.reasons else None


@dataclass(frozen=True)
class UnsealResult:
    """整体解封复核结果。

    Attributes:
        accepted: 是否成功恢复消息。
        message: 恢复出的消息（子群元素）；失败时为 None。
        used_indexes: 实际参与插值的解封包编号（输入列表下标，升序）。
        used_coordinates: 实际使用的份额坐标（升序，与 used_indexes 对应）。
        verdicts: 每份解封包的逐份复核结论，顺序与输入一致。
        derived_public_key: 由合格份额承诺插值得到的公钥 g^{f(0)}。
        reason: 整体失败原因；成功时为 None。
    """

    accepted: bool
    message: int | None
    used_indexes: tuple[int, ...]
    used_coordinates: tuple[int, ...]
    verdicts: tuple[ShareVerdict, ...]
    derived_public_key: int | None
    reason: str | None = None


def _check_packet(
    group: GroupParams,
    case_id: str,
    ciphertext: Ciphertext,
    packet: HolderPacket,
) -> list[str]:
    """对单份解封包执行除坐标冲突外的全部检查，返回原因列表。"""
    reasons: list[str] = []
    t = packet.transcript

    # 1. 坐标合法性：非零 Z_q 标量。
    if not group.is_scalar(packet.coordinate) or packet.coordinate == 0:
        reasons.append(REASONS.BAD_COORDINATE)

    # 2. 群成员归属：承诺、局部解密、笔录双方承诺值。
    subgroup_values = (
        packet.commitment,
        packet.partial,
        t.a,
        t.b,
        t.verifier_u,
    )
    if any(not group.in_subgroup(v) for v in subgroup_values):
        reasons.append(REASONS.ELEMENT_OUT_OF_SUBGROUP)

    # 3. 笔录上下文：错案笔录（案件编号/密文分量不一致）。
    if (
        t.case_id != case_id
        or t.c1 != ciphertext.c1
        or t.c2 != ciphertext.c2
    ):
        reasons.append(REASONS.WRONG_CASE)

    # 笔录承诺值还须与封面包中的承诺/局部解密一致，否则挑战绑定被绕过。
    if t.commitment != packet.commitment or t.partial != packet.partial:
        reasons.append(REASONS.TRANSCRIPT_MISMATCH)

    # 挑战、应答与审计方私有随机数必须是合法标量（防越界值注入）。
    scalar_fields_ok = (
        group.is_scalar(t.challenge)
        and group.is_scalar(t.response)
        and group.is_scalar(t.verifier_nonce)
    )
    if not scalar_fields_ok:
        reasons.append(REASONS.CHALLENGE_MISMATCH)
    else:
        # 审计方承诺打开：g^{e0} == u，失败说明承诺值被替换。
        if pow(group.g, t.verifier_nonce, group.p) != t.verifier_u:
            reasons.append(REASONS.CHALLENGE_MISMATCH)

    # 4. 挑战绑定：重算挑战并比对（独立于上面的标量检查）。
    if derive_challenge(group, t) != t.challenge:
        reasons.append(REASONS.CHALLENGE_MISMATCH)

    # 5. DLEQ 代数验证。即使标量越界也照常计算，便于完整标注原因；
    #    verify_dleq 内部对非法标量直接返回 False。
    if not verify_dleq(group, t):
        reasons.append(REASONS.INVALID_DLEQ)

    return reasons


def review_unseal(
    group: GroupParams,
    case_id: str,
    ciphertext: Ciphertext,
    expected_public_key: int,
    packets: list[HolderPacket],
    threshold: int,
) -> UnsealResult:
    """门限解封复核主入口。

    Args:
        group: 群参数。
        case_id: 本次解封的案件编号。
        ciphertext: 待解封密文 (c1, c2)。
        expected_public_key: 案件登记的公钥 y = g^{f(0)}，用于核对
            合格份额承诺插值出的公钥是否一致。
        packets: 各保管员提交的解封包。
        threshold: 门限 t。

    Returns:
        :class:`UnsealResult`，包含逐份结论、实际使用编号与恢复消息。
    """
    if threshold < 1:
        raise ValueError("threshold must be at least 1")

    # 请求级前置检查：密文与公钥本身必须是子群元素。
    if not group.in_subgroup(ciphertext.c1) or not group.in_subgroup(ciphertext.c2):
        raise ValueError("ciphertext contains an element outside the subgroup")
    if not group.in_subgroup(expected_public_key):
        raise ValueError("expected public key is outside the subgroup")

    per_packet_reasons: list[list[str]] = [
        _check_packet(group, case_id, ciphertext, packet) for packet in packets
    ]

    # 跨包检查：坐标冲突。只在坐标本身合法的包之间统计，
    # 所有共用同一坐标的包都被标注，无法判断谁是“原件”。
    seen: dict[int, list[int]] = {}
    for idx, packet in enumerate(packets):
        if group.is_scalar(packet.coordinate) and packet.coordinate != 0:
            seen.setdefault(packet.coordinate, []).append(idx)
    for coordinate, indexes in seen.items():
        if len(indexes) > 1:
            for idx in indexes:
                per_packet_reasons[idx].append(REASONS.COORDINATE_CONFLICT)

    verdicts = tuple(
        ShareVerdict(
            index=idx,
            holder_id=packet.holder_id,
            coordinate=packet.coordinate,
            valid=not per_packet_reasons[idx],
            reasons=tuple(per_packet_reasons[idx]),
        )
        for idx, packet in enumerate(packets)
    )

    # 合格份额按坐标升序使用，保证恢复过程确定可复现。
    qualified = [
        (packet.coordinate, packet.partial, idx)
        for idx, packet in enumerate(packets)
        if not per_packet_reasons[idx]
    ]
    qualified.sort(key=lambda item: item[0])

    if len(qualified) < threshold:
        return UnsealResult(
            accepted=False,
            message=None,
            used_indexes=(),
            used_coordinates=(),
            verdicts=verdicts,
            derived_public_key=None,
            reason=REASONS.BELOW_THRESHOLD,
        )

    chosen = qualified[:threshold]
    used_indexes = tuple(idx for _, _, idx in chosen)
    used_coordinates = tuple(x for x, _, _ in chosen)
    used_for_decrypt = [(x, d_i) for x, d_i, _ in chosen]

    # 用公开承诺做同坐标零点插值，独立导出公钥 g^{f(0)} 并与登记公钥核对。
    commitment_by_x = {packet.coordinate: packet.commitment for packet in packets}
    p = group.p
    derived_key = 1
    for x_i, _, _ in chosen:
        lam = lagrange_coefficient(group, x_i, list(used_coordinates))
        derived_key = (derived_key * pow(commitment_by_x[x_i], lam, p)) % p
    if derived_key != expected_public_key:
        return UnsealResult(
            accepted=False,
            message=None,
            used_indexes=used_indexes,
            used_coordinates=used_coordinates,
            verdicts=verdicts,
            derived_public_key=derived_key,
            reason=REASONS.PUBLIC_KEY_MISMATCH,
        )

    message = decrypt_message(group, ciphertext, used_for_decrypt)
    return UnsealResult(
        accepted=True,
        message=message,
        used_indexes=used_indexes,
        used_coordinates=used_coordinates,
        verdicts=verdicts,
        derived_public_key=derived_key,
    )
