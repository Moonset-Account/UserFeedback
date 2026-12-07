"""audit_relation —— 两份审计表线性关系的 Pedersen 盲因子差知识证明。

公开 API 快速上手::

    from audit_relation import (
        GroupParams, Pedersen, TableHeader, PublicTable, SecretTable,
        Relation, Term, RowLink, resolve_link, links_by_audit_sequence,
        make_secret_table, prove_relation, verify_relation,
    )
    from audit_relation.synthetic import synthetic_group

    group = synthetic_group()          # 真实部署请传入调用方的强群参数
    ha = TableHeader("A", "A-v1", ("amount", "tax"))
    hb = TableHeader("B", "B-v1", ("total",))
    relation = Relation((Term(0, 1), Term(1, 2)), b_column=0, constant=7)

    secret_a = make_secret_table(ha, ["AUD-1"], [[100, 5]], group=group, rng=rng)
    secret_b = make_secret_table(hb, ["AUD-1"], [[110]], group=group, rng=rng)
    links = links_by_audit_sequence(secret_a, secret_b)
    proof = prove_relation(group, relation, links, secret_a, secret_b, rng=rng)

    public_a, public_b = secret_a.public(group), secret_b.public(group)
    report = verify_relation(group, relation, public_a, public_b, proof)
    assert report.ok

本包仅使用 Python 标准库，不联网、不安装依赖；它实现题面规定的
防御性核验协议，不包含任何攻击或利用代码。
"""

from __future__ import annotations

from .codec import proof_from_dict, proof_from_json, proof_to_dict, proof_to_json
from .errors import (
    AuditRelationError,
    GroupParamsError,
    ProofGenerationError,
    ProofVerificationError,
    RelationNotSatisfied,
    RowBindingError,
    SpecError,
    TableFormatError,
)
from .group import GroupParams, generate_group_params, generate_prime, is_prime
from .model import (
    AUDIT_ID_MISMATCH,
    AUDIT_SEQUENCE_MISMATCH,
    CONTEXT_MISMATCH,
    DUPLICATE_ROW_BINDING,
    LINK_METADATA_MISMATCH,
    OK,
    PROOF_COUNT_MISMATCH,
    PROOF_INVALID,
    PROOF_MALFORMED,
    ROW_INDEX_OUT_OF_RANGE,
    PublicTable,
    Relation,
    RelationProof,
    RowEndpoint,
    RowLink,
    RowProof,
    RowResult,
    SecretTable,
    TableHeader,
    Term,
    VerificationReport,
    links_by_audit_sequence,
    make_secret_table,
    resolve_endpoint,
    resolve_link,
    resolve_links,
    sequence_at,
)
from .pedersen import Pedersen
from .protocol import (
    binding_issues,
    combined_commitment,
    duplicate_binding_positions,
    normalize_relation,
    prove_relation,
    prove_single_row,
    verify_relation,
    verify_row,
)
from . import synthetic

__version__ = "1.0.0"

__all__ = [
    # 群与承诺
    "GroupParams",
    "generate_group_params",
    "generate_prime",
    "is_prime",
    "Pedersen",
    # 表与关系模型
    "TableHeader",
    "PublicTable",
    "SecretTable",
    "make_secret_table",
    "Term",
    "Relation",
    # 行对应
    "RowEndpoint",
    "RowLink",
    "resolve_endpoint",
    "resolve_link",
    "resolve_links",
    "links_by_audit_sequence",
    "sequence_at",
    # 证明与报告
    "RowProof",
    "RelationProof",
    "RowResult",
    "VerificationReport",
    "prove_single_row",
    "prove_relation",
    "verify_row",
    "verify_relation",
    "normalize_relation",
    "binding_issues",
    "combined_commitment",
    "duplicate_binding_positions",
    # 序列化
    "proof_to_dict",
    "proof_to_json",
    "proof_from_dict",
    "proof_from_json",
    # 错误
    "AuditRelationError",
    "GroupParamsError",
    "TableFormatError",
    "SpecError",
    "RowBindingError",
    "RelationNotSatisfied",
    "ProofGenerationError",
    "ProofVerificationError",
    # 结果码
    "OK",
    "ROW_INDEX_OUT_OF_RANGE",
    "LINK_METADATA_MISMATCH",
    "AUDIT_SEQUENCE_MISMATCH",
    "AUDIT_ID_MISMATCH",
    "DUPLICATE_ROW_BINDING",
    "CONTEXT_MISMATCH",
    "PROOF_MALFORMED",
    "PROOF_INVALID",
    "PROOF_COUNT_MISMATCH",
    "synthetic",
    "__version__",
]
