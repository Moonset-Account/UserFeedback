"""专线客户端策略路径核验库（本地、确定性、纯标准库实现）。

本库只负责 X.509 风格的证书策略（certificate policy）路径核验，
签名核验假定已在调用方完成。公开入口见 :func:`policy_path.verify`。
"""

from .model import (
    ANY_POLICY,
    Budgets,
    Cert,
    PolicyConstraints,
    PolicyMatch,
    PolicyStep,
    QualificationResult,
    Reason,
    Status,
    TrustAnchor,
    VerificationReport,
)
from .verifier import verify

__all__ = [
    "ANY_POLICY",
    "Budgets",
    "Cert",
    "PolicyConstraints",
    "PolicyMatch",
    "PolicyStep",
    "QualificationResult",
    "Reason",
    "Status",
    "TrustAnchor",
    "VerificationReport",
    "verify",
]

__version__ = "1.0.0"
