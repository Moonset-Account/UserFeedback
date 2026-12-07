"""确定性 transcript 编码与挑战派生。

挑战（Fiat-Shamir）覆盖的公开声明包括：

* 域分隔标签与群参数 ``(p, q, g, h)``（证明不能跨群参数搬运）；
* 甲、乙两表的 ``table_id``、``version``、``field_order``（字段顺序）；
* 线性关系的每个 ``(列下标, 列名, 按 q 规约后的系数)``、乙表列、公开常数；
* 行对应链接（双方审核编号、行下标、同编号出现序号）；
* 本行涉及的原始承诺与组合承诺 ``Ctilde``；
* Schnorr 随机数承诺 ``T = h^k``。

其中“绑定上下文摘要”只覆盖前四类（不含承诺与 nonce），用于在核验报告中
精确识别“把单条证明搬到另一个字段顺序/版本/系数/常数上下文”的行为；
密码学安全性仍由完整 transcript 上的 Schnorr 方程保证。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .group import GroupParams
from .model import NormalizedRelation, RowLink, TableHeader

DOMAIN = "audit-linear-pedersen-blind-difference"
VERSION = "v1"
DOMAIN_TAG = f"{DOMAIN}/{VERSION}".encode("utf-8")


def canonical_bytes(obj: Any) -> bytes:
    """把仅含 str/int/None/bool/list/tuple/dict 的数据编码为确定字节。

    使用排序键、无空白、不允许 NaN；元组与列表在 JSON 中同为数组，
    本协议中二者语义一致。所有整数均为 Python 任意精度整数。
    """
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def hash_to_scalar(data: bytes, q: int) -> int:
    """把任意字节串经 SHA-256 计数器扩展后映射到 ``Z_q``（按给定阶规约）。"""
    need_bytes = (q.bit_length() + 7) // 8
    buffer = bytearray()
    counter = 0
    while len(buffer) < need_bytes:
        buffer.extend(
            hashlib.sha256(
                data + b"\x00" + counter.to_bytes(4, "big")
            ).digest()
        )
        counter += 1
    return int.from_bytes(bytes(buffer[:need_bytes]), "big") % q


def _header_obj(header: TableHeader) -> dict[str, Any]:
    return {
        "table_id": header.table_id,
        "version": header.version,
        "field_order": list(header.field_order),
    }


def binding_context(
    group: GroupParams,
    header_a: TableHeader,
    header_b: TableHeader,
    relation: NormalizedRelation,
    link: RowLink,
) -> dict[str, Any]:
    """构造不含承诺/nonce 的绑定上下文字典（证明与核验必须逐字节一致）。"""
    return {
        "domain": DOMAIN,
        "protocol_version": VERSION,
        "group": {
            "p": group.p,
            "q": group.q,
            "g": group.g,
            "h": group.h,
        },
        "table_a": _header_obj(header_a),
        "table_b": _header_obj(header_b),
        "relation": {
            "a_terms": [
                {
                    "column_index": term.column,
                    "column_name": header_a.field_order[term.column],
                    "coefficient": term.coefficient,  # 已按 q 规约
                }
                for term in relation.a_terms
            ],
            "b_column": {
                "index": relation.b_column,
                "name": header_b.field_order[relation.b_column],
            },
            "constant": relation.constant,  # 已按 q 规约
        },
        "row_link": {
            "a_audit_id": link.a.audit_id,
            "a_row_index": link.a.row_index,
            "a_sequence": link.a.sequence,
            "b_audit_id": link.b.audit_id,
            "b_row_index": link.b.row_index,
            "b_sequence": link.b.sequence,
        },
    }


def context_digest_hex(context: dict[str, Any]) -> str:
    """绑定上下文的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(canonical_bytes(context)).hexdigest()


def fiat_shamir_challenge(
    context: dict[str, Any],
    involved_commitments: tuple[int, ...],
    combined_commitment: int,
    nonce: int,
    q: int,
) -> int:
    """对完整 transcript 派生 Schnorr 挑战 e ∈ Z_q。"""
    transcript = dict(context)
    transcript["statement"] = {
        "involved_commitments": list(involved_commitments),
        "combined_commitment": combined_commitment,
    }
    transcript["schnorr_nonce_T"] = nonce
    return hash_to_scalar(DOMAIN_TAG + b"|fs-challenge|" + canonical_bytes(transcript), q)
