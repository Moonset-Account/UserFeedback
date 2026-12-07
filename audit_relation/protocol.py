"""线性关系盲因子差知识证明的生成与核验模块。

协议回顾（乘法群记号，群阶 q，Pedersen 基 g,h）：

题面关系（模 q）::

    Σ_j α_j · A[v][j] = B[k] + c

对一行配对 ``(ia, ib)``，从公开承诺计算组合承诺::

    D = Π_j C_A[ia][j]^α_j · C_B[ib][k]^{-1} · g^{-c} mod p

若关系成立，则指数上的列值部分恰好消去常数 c::

    D = h^R,  R = Σ_j α_j · r_A[ia][j] - r_B[ib][k] (mod q)

证明方用 Schnorr 知识证明证明自己知道 ``D`` 以 ``h`` 为底的离散对数
``R``：取随机 ``k``，``T = h^k``；Fiat-Shamir 挑战
``e = H(绑定上下文, 承诺, D, T) mod q``；应答 ``s = k + e·R mod q``。
核验方程::

    T == h^s · D^{-e} mod p

结合 Pedersen 的绑定性，该证明同时认证线性列值关系成立，且证明本身
不暴露任何列值或盲因子（Schnorr 应答被随机 nonce 掩码）。
"""

from __future__ import annotations

import hmac
import secrets
from typing import Optional, Sequence

from .errors import (
    ProofGenerationError,
    RelationNotSatisfied,
    RowBindingError,
    SpecError,
)
from .group import GroupParams
from .model import (
    AUDIT_ID_MISMATCH,
    AUDIT_SEQUENCE_MISMATCH,
    BINDING_CODE_PRIORITY,
    CONTEXT_MISMATCH,
    DUPLICATE_ROW_BINDING,
    LINK_METADATA_MISMATCH,
    OK,
    PROOF_COUNT_MISMATCH,
    PROOF_INVALID,
    PROOF_MALFORMED,
    ROW_INDEX_OUT_OF_RANGE,
    Relation,
    RelationProof,
    RowLink,
    RowProof,
    RowResult,
    SecretTable,
    VerificationReport,
    PublicTable,
    NormalizedRelation,
    sequence_at,
)
from .transcript import (
    binding_context,
    context_digest_hex,
    fiat_shamir_challenge,
)


def _default_rng():
    return secrets.SystemRandom()


def normalize_relation(relation: Relation, q: int, header_a, header_b) -> NormalizedRelation:
    """校验列下标并把系数/常数按给定阶 q 规约到 [0, q)。"""
    if not isinstance(relation, Relation):
        raise SpecError("relation 必须是 Relation 实例")
    terms = []
    for term in relation.a_terms:
        col = term.column
        if isinstance(col, bool) or not isinstance(col, int):
            raise SpecError("Term.column 必须是整数下标")
        if not (0 <= col < header_a.column_count):
            raise SpecError(
                f"甲表列下标 {col} 超出字段顺序范围 [0, {header_a.column_count})"
            )
        terms.append(type(term)(column=col, coefficient=int(term.coefficient) % q))
    b_col = relation.b_column
    if isinstance(b_col, bool) or not isinstance(b_col, int):
        raise SpecError("Relation.b_column 必须是整数下标")
    if not (0 <= b_col < header_b.column_count):
        raise SpecError(
            f"乙表列下标 {b_col} 超出字段顺序范围 [0, {header_b.column_count})"
        )
    return NormalizedRelation(
        a_terms=tuple(terms),
        b_column=b_col,
        constant=int(relation.constant) % q,
    )


def binding_issues(link: RowLink, table_a: PublicTable, table_b: PublicTable) -> list[str]:
    """检查一条行链接与两张表的实际审核编号/行位置是否一致。

    返回错误码列表（空列表表示绑定有效）。这是独立于密码学证明的
    “错误绑定行”判定层。
    """
    issues: list[str] = []
    la, lb = link.a, link.b
    na = table_a.row_count
    nb = table_b.row_count

    a_in_range = isinstance(la.row_index, int) and not isinstance(la.row_index, bool) \
        and 0 <= la.row_index < na
    b_in_range = isinstance(lb.row_index, int) and not isinstance(lb.row_index, bool) \
        and 0 <= lb.row_index < nb

    if not a_in_range:
        issues.append(ROW_INDEX_OUT_OF_RANGE)
    else:
        actual_aid = table_a.audit_ids[la.row_index]
        if la.audit_id != actual_aid:
            issues.append(LINK_METADATA_MISMATCH)
        if la.sequence != sequence_at(table_a.audit_ids, la.row_index):
            issues.append(AUDIT_SEQUENCE_MISMATCH)

    if not b_in_range:
        issues.append(ROW_INDEX_OUT_OF_RANGE)
    else:
        actual_bid = table_b.audit_ids[lb.row_index]
        if lb.audit_id != actual_bid:
            issues.append(LINK_METADATA_MISMATCH)
        if lb.sequence != sequence_at(table_b.audit_ids, lb.row_index):
            issues.append(AUDIT_SEQUENCE_MISMATCH)

    if a_in_range and b_in_range:
        aid_a = table_a.audit_ids[la.row_index]
        aid_b = table_b.audit_ids[lb.row_index]
        if aid_a != aid_b:
            issues.append(AUDIT_ID_MISMATCH)
        elif la.sequence != lb.sequence:
            # 同一审核编号下必须按出现序号逐行对应（第 k 行对第 k 行）。
            issues.append(AUDIT_SEQUENCE_MISMATCH)

    # 按稳定优先级去重排序，保证主错误码确定。
    unique = set(issues)
    return [code for code in BINDING_CODE_PRIORITY if code in unique]


def duplicate_binding_positions(links: Sequence[RowLink]) -> set[int]:
    """返回在甲侧或乙侧重复出现的链接位置集合（涉及重复绑定的所有位置）。"""
    seen_a: dict[int, int] = {}
    seen_b: dict[int, int] = {}
    duplicated: set[int] = set()
    for i, link in enumerate(links):
        ai, bi = link.a.row_index, link.b.row_index
        if ai in seen_a:
            duplicated.add(i)
            duplicated.add(seen_a[ai])
        else:
            seen_a[ai] = i
        if bi in seen_b:
            duplicated.add(i)
            duplicated.add(seen_b[bi])
        else:
            seen_b[bi] = i
    return duplicated


def combined_commitment(
    group: GroupParams,
    rel: NormalizedRelation,
    table_a: PublicTable,
    a_row: int,
    table_b: PublicTable,
    b_row: int,
) -> int:
    """计算 D = Π C_A^α · C_B^{-1} · g^{-c} mod p（题面关系的组合承诺）。"""
    d = 1
    for term in rel.a_terms:
        commitment = table_a.commitments[a_row][term.column]
        d = group.multiply(d, group.exponent(commitment, term.coefficient))
    b_commitment = table_b.commitments[b_row][rel.b_column]
    d = group.multiply(d, group.inverse(b_commitment))
    d = group.multiply(d, group.exponent(group.g, (-rel.constant) % group.q))
    return d % group.p


def _involved_commitments(
    rel: NormalizedRelation,
    table_a: PublicTable,
    a_row: int,
    table_b: PublicTable,
    b_row: int,
) -> tuple[int, ...]:
    return (
        tuple(table_a.commitments[a_row][term.column] for term in rel.a_terms)
        + (table_b.commitments[b_row][rel.b_column],)
    )


def _prove_row(
    group: GroupParams,
    relation: Relation,
    link: RowLink,
    table_a: PublicTable,
    table_b: PublicTable,
    secret_a: SecretTable,
    secret_b: SecretTable,
    rng,
) -> RowProof:
    q = group.q
    rel = normalize_relation(relation, q, table_a.header, table_b.header)

    issues = binding_issues(link, table_a, table_b)
    if issues:
        raise RowBindingError(
            f"行绑定无效，无法生成证明：{issues}；链接="
            f"甲(audit={link.a.audit_id!r},row={link.a.row_index},"
            f"seq={link.a.sequence}) 乙(audit={link.b.audit_id!r},"
            f"row={link.b.row_index},seq={link.b.sequence})"
        )

    ia, ib = link.a.row_index, link.b.row_index

    # 1) 证明方先按模 q 复核关系确实成立，避免为假关系签发证明。
    value_lhs = 0
    for term in rel.a_terms:
        value_lhs = (
            value_lhs + term.coefficient * int(secret_a.values[ia][term.column])
        ) % q
    value_b = int(secret_b.values[ib][rel.b_column]) % q
    if (value_lhs - value_b - rel.constant) % q != 0:
        raise RelationNotSatisfied(
            "给定秘密值不满足题面线性关系（按群阶 q 规约后）："
            f"Σα_j·A[{ia}][j]={value_lhs}, B[{ib}][{rel.b_column}]={value_b}, "
            f"c={rel.constant}, q={q}"
        )

    # 2) 计算盲因子差 R = Σ α_j rA_j - rB_k (mod q)。
    blind_diff = 0
    for term in rel.a_terms:
        blind_diff = (
            blind_diff
            + term.coefficient * int(secret_a.blinds[ia][term.column])
        ) % q
    blind_diff = (
        blind_diff - int(secret_b.blinds[ib][rel.b_column])
    ) % q

    # 3) 从公开承诺重建组合承诺，并验证它恰为 h^R。
    combined = combined_commitment(group, rel, table_a, ia, table_b, ib)
    if group.exponent(group.h, blind_diff) != combined:
        raise ProofGenerationError(
            "组合承诺不等于 h^R：秘密开口与公开承诺不一致，或关系/盲因子计算有误"
        )

    # 4) Schnorr 证明 + Fiat-Shamir 挑战。
    nonce_k = rng.randrange(1, q)
    nonce_t = group.exponent(group.h, nonce_k)

    context = binding_context(group, table_a.header, table_b.header, rel, link)
    digest = context_digest_hex(context)
    involved = _involved_commitments(rel, table_a, ia, table_b, ib)
    challenge_e = fiat_shamir_challenge(
        context, involved, combined, nonce_t, q
    )
    response_s = (nonce_k + challenge_e * blind_diff) % q

    return RowProof(
        context_digest=digest,
        challenge=challenge_e,
        nonce=nonce_t,
        response=response_s,
    )


def prove_single_row(
    group: GroupParams,
    relation: Relation,
    link: RowLink,
    secret_a: SecretTable,
    secret_b: SecretTable,
    rng=None,
) -> RowProof:
    """为单条行对应生成盲因子差知识证明（返回 :class:`RowProof`）。"""
    group.ensure_valid()
    table_a = secret_a.public(group)
    table_b = secret_b.public(group)
    return _prove_row(
        group, relation, link, table_a, table_b, secret_a, secret_b,
        rng or _default_rng(),
    )


def prove_relation(
    group: GroupParams,
    relation: Relation,
    links: Sequence[RowLink],
    secret_a: SecretTable,
    secret_b: SecretTable,
    rng=None,
) -> RelationProof:
    """为一组逐行对应生成批量关系证明（每行一个独立的上下文绑定 Schnorr 证明）。"""
    group.ensure_valid()
    links_tuple = tuple(links)
    if not links_tuple:
        raise SpecError("至少需要一条 RowLink")
    duplicated = duplicate_binding_positions(links_tuple)
    if duplicated:
        raise RowBindingError(
            f"链接集合存在重复行绑定，位置 {sorted(duplicated)}；"
            "多行共用审核编号时必须逐行一一对应"
        )
    table_a = secret_a.public(group)
    table_b = secret_b.public(group)
    rng = rng or _default_rng()
    rows = tuple(
        _prove_row(
            group, relation, link, table_a, table_b, secret_a, secret_b, rng
        )
        for link in links_tuple
    )
    return RelationProof(links=links_tuple, rows=rows)


def _proof_shape_valid(group: GroupParams, proof: RowProof) -> bool:
    q = group.q
    if not isinstance(proof, RowProof):
        return False
    if not isinstance(proof.context_digest, str) or len(proof.context_digest) != 64:
        return False
    for name, value in (("challenge", proof.challenge), ("response", proof.response)):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if not (0 <= value < q):
            return False
    if isinstance(proof.nonce, bool) or not isinstance(proof.nonce, int):
        return False
    if not group.is_subgroup_element(proof.nonce):
        return False
    return True


def _check_row(
    group: GroupParams,
    rel: NormalizedRelation,
    link: RowLink,
    table_a: PublicTable,
    table_b: PublicTable,
    proof: RowProof,
    position: int,
    duplicated: bool,
) -> RowResult:
    issues = binding_issues(link, table_a, table_b)
    binding_ok = not issues and not duplicated

    ia = link.a.row_index if isinstance(link.a.row_index, int) else None
    ib = link.b.row_index if isinstance(link.b.row_index, int) else None
    audit_a = table_a.audit_ids[ia] if (
        ia is not None and 0 <= ia < table_a.row_count
    ) else link.a.audit_id
    audit_b = table_b.audit_ids[ib] if (
        ib is not None and 0 <= ib < table_b.row_count
    ) else link.b.audit_id

    context_ok = False
    equation_ok: Optional[bool] = None
    malformed = not _proof_shape_valid(group, proof)

    crypto_available = (
        ia is not None and ib is not None
        and 0 <= ia < table_a.row_count and 0 <= ib < table_b.row_count
    )
    if crypto_available:
        try:
            context = binding_context(group, table_a.header, table_b.header, rel, link)
            digest = context_digest_hex(context)
            context_ok = hmac.compare_digest(digest, proof.context_digest)

            combined = combined_commitment(group, rel, table_a, ia, table_b, ib)
            involved = _involved_commitments(rel, table_a, ia, table_b, ib)
            challenge_e = fiat_shamir_challenge(
                context, involved, combined, proof.nonce, group.q
            )
            # 核验方程：T ?= h^s · D^{-e} mod p
            rhs = group.multiply(
                group.exponent(group.h, proof.response),
                group.exponent(combined, (-challenge_e) % group.q),
            )
            equation_ok = (rhs == proof.nonce)
        except (ValueError, ZeroDivisionError, OverflowError):
            equation_ok = False

    if not binding_ok:
        if issues:
            code = next(c for c in BINDING_CODE_PRIORITY if c in issues)
        else:
            code = DUPLICATE_ROW_BINDING
    elif malformed:
        code = PROOF_MALFORMED
    elif not context_ok:
        code = CONTEXT_MISMATCH
    elif equation_ok is False:
        code = PROOF_INVALID
    else:
        code = OK

    ok = code == OK
    reason = {
        ROW_INDEX_OUT_OF_RANGE: "行下标越界，无法定位承诺行",
        LINK_METADATA_MISMATCH: "链接中声明的审核编号与表内实际审核编号不一致",
        AUDIT_SEQUENCE_MISMATCH: "同一审核编号下的出现序号未逐行对应（或链接元数据序号不符）",
        AUDIT_ID_MISMATCH: "甲乙两行的审核编号不同，属于错误绑定",
        DUPLICATE_ROW_BINDING: "该行在链接集合中被重复绑定（甲或乙行被多个链接引用）",
        CONTEXT_MISMATCH: "证明绑定的版本/字段顺序/系数/常数/群参数/行链接与当前核验上下文不一致（证明被搬运）",
        PROOF_MALFORMED: "证明字段类型或取值范围不合法",
        PROOF_INVALID: "Schnorr 盲因子差方程不成立（承诺、应答或挑战被篡改，或关系不成立）",
        OK: "绑定、上下文与盲因子差知识证明均有效",
    }[code]

    detail = (
        f"位置 {position}: 甲表行下标 {ia}（审核编号 {audit_a!r}，"
        f"第 {link.a.sequence} 条）↔ 乙表行下标 {ib}（审核编号 {audit_b!r}，"
        f"第 {link.b.sequence} 条）— {reason}"
    )

    return RowResult(
        position=position,
        code=code,
        ok=ok,
        binding_ok=binding_ok,
        context_ok=context_ok,
        equation_ok=equation_ok,
        a_row=ia,
        b_row=ib,
        audit_a=audit_a,
        audit_b=audit_b,
        detail=detail,
    )


def verify_row(
    group: GroupParams,
    relation: Relation,
    link: RowLink,
    table_a: PublicTable,
    table_b: PublicTable,
    proof: RowProof,
    position: int = 0,
) -> RowResult:
    """核验单条行证明，返回结构化 :class:`RowResult`（不抛核验失败异常）。"""
    group.ensure_valid()
    rel = normalize_relation(relation, group.q, table_a.header, table_b.header)
    return _check_row(
        group, rel, link, table_a, table_b, proof, position, duplicated=False
    )


def verify_relation(
    group: GroupParams,
    relation: Relation,
    table_a: PublicTable,
    table_b: PublicTable,
    proof: RelationProof,
    links: Optional[Sequence[RowLink]] = None,
) -> VerificationReport:
    """核验整组行证明。

    ``links`` 缺省时使用证明生成时携带的链接；合规方也可传入自己认定的
    逐行对应链接（例如按 ``(审核编号, 序号)`` 重新解析），此时报告会逐行
    指出错误绑定或被搬运的证明。任何单行失败都不会中断整批核验。
    """
    group.ensure_valid()
    if not isinstance(proof, RelationProof):
        raise SpecError("proof 必须是 RelationProof")

    use_links: tuple[RowLink, ...] = tuple(proof.links if links is None else links)
    rel = normalize_relation(relation, group.q, table_a.header, table_b.header)

    global_errors: list[str] = []
    if len(use_links) != len(proof.rows):
        global_errors.append(
            f"待核验链接数 {len(use_links)} 与证明包含的行数 "
            f"{len(proof.rows)} 不一致，无法逐行对齐"
        )
        results = (
            RowResult(
                position=0,
                code=PROOF_COUNT_MISMATCH,
                ok=False,
                binding_ok=False,
                context_ok=False,
                equation_ok=None,
                a_row=None,
                b_row=None,
                audit_a=None,
                audit_b=None,
                detail=global_errors[-1],
            ),
        )
        return VerificationReport(
            ok=False, results=results, global_errors=tuple(global_errors)
        )

    duplicated = duplicate_binding_positions(use_links)
    results = tuple(
        _check_row(
            group, rel, link, table_a, table_b, row_proof, i,
            duplicated=i in duplicated,
        )
        for i, (link, row_proof) in enumerate(zip(use_links, proof.rows))
    )
    return VerificationReport(
        ok=all(result.ok for result in results),
        results=results,
        global_errors=tuple(global_errors),
    )
