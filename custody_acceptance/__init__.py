"""保管室线性分片审批验收库（custody_acceptance）。

公开 API 速览::

    from custody_acceptance import (
        verify_acceptance, audit, LinearSharingScheme,
        parse_condition, evaluate_condition, is_prime,
    )

    report = verify_acceptance(
        prime=101,
        matrix=[[1, 1], [1, 2], [1, 4]],
        holders=["alice", "bob", "carol"],
        condition={"op": "threshold", "k": 2,
                   "children": ["alice", "bob", "carol"]},
    )
    print(report.matches)                 # True
    print(report.render_text())           # 中文验收报告

详见 README.md。本库只使用 Python 标准库，要求 Python 3.11+。
"""

from __future__ import annotations

from .audit import (
    APPROVED_ONLY,
    SCHEME_ONLY,
    AcceptanceReport,
    Verdict,
    audit,
    verify_acceptance,
)
from .condition import (
    AllOf,
    AnyOf,
    Condition,
    Party,
    Threshold,
    condition_party_names,
    condition_to_dict,
    describe_condition,
    evaluate_condition,
    parse_condition,
)
from .field import is_prime, matrix_rank, modinv, rref, solve_linear
from .report import render_report
from .scheme import (
    Coefficients,
    IndistinguishabilityWitness,
    LinearSharingScheme,
    ReconstructionError,
    SchemeError,
    SharingInput,
)

__version__ = "1.0.0"

__all__ = [
    # 顶层入口
    "verify_acceptance",
    "audit",
    "render_report",
    "AcceptanceReport",
    "Verdict",
    "APPROVED_ONLY",
    "SCHEME_ONLY",
    # 方案与见证
    "LinearSharingScheme",
    "Coefficients",
    "SharingInput",
    "IndistinguishabilityWitness",
    "SchemeError",
    "ReconstructionError",
    # 条件
    "parse_condition",
    "evaluate_condition",
    "condition_party_names",
    "condition_to_dict",
    "describe_condition",
    "Condition",
    "Party",
    "AnyOf",
    "AllOf",
    "Threshold",
    # 域与线性代数
    "is_prime",
    "modinv",
    "rref",
    "solve_linear",
    "matrix_rank",
    # 版本
    "__version__",
]
