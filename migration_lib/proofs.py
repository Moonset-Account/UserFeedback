"""两项历史证明的签发与校验（本地合成 HMAC 证明）。

题面规定输入包含“两项历史证明”：

1. ``sensitive_since_creation``：对象自生成起即为敏感；
2. ``no_plaintext_export``：对象从未被允许明文导出。

这里用 HMAC-SHA256 对规范化声明做完整性保护，密钥来自本地
:class:`~migration_lib.model.KeyRing`。这是离线合成数据的防御性校验
构件，不替代真实 PKI。
"""

from __future__ import annotations

import hmac
from typing import Any, Mapping

from .codec import canonical_bytes
from .model import HistoricalProof, KeyRing, REQUIRED_PROOF_KINDS


def proof_unsigned_payload(proof: HistoricalProof) -> dict[str, Any]:
    """参与签名的证明载荷（不含 mac）。"""
    return {
        "proof_id": proof.proof_id,
        "kind": proof.kind,
        "subject_name": proof.subject_name,
        "subject_version": proof.subject_version,
        "issuer": proof.issuer,
        "issued_at": proof.issued_at,
        "statement": dict(proof.statement),
    }


def compute_proof_mac(proof: HistoricalProof, key: bytes) -> str:
    return hmac.new(key, canonical_bytes(proof_unsigned_payload(proof)), "sha256").hexdigest()


def issue_historical_proof(
    *,
    proof_id: str,
    kind: str,
    subject_name: str,
    subject_version: int,
    issuer: str,
    key: bytes | str,
    issued_at: str,
    statement: Mapping[str, Any] | None = None,
) -> HistoricalProof:
    """签发一项历史证明（自动计算 MAC）。"""
    secret = key.encode("utf-8") if isinstance(key, str) else key
    proof = HistoricalProof(
        proof_id=proof_id,
        kind=kind,
        subject_name=subject_name,
        subject_version=subject_version,
        issuer=issuer,
        issued_at=issued_at,
        statement=dict(statement or {}),
        mac="",
    )
    mac = compute_proof_mac(proof, secret)
    return HistoricalProof(**{**proof.__dict__, "mac": mac})


def verify_historical_proof(proof: HistoricalProof, key: bytes | str) -> bool:
    """常量时间比较证明 MAC。"""
    secret = key.encode("utf-8") if isinstance(key, str) else key
    if not proof.mac:
        return False
    expected = compute_proof_mac(proof, secret)
    return hmac.compare_digest(expected, proof.mac)


def issue_required_proofs(
    *,
    name: str,
    version: int,
    issuer: str,
    key: bytes | str,
    issued_at: str = "2026-01-01T00:00:00Z",
) -> tuple[HistoricalProof, HistoricalProof]:
    """一次性签发题面要求的两项历史证明。"""
    sensitive_proof = issue_historical_proof(
        proof_id=f"proof-sensitive-{name}-v{version}",
        kind=REQUIRED_PROOF_KINDS[0],
        subject_name=name,
        subject_version=version,
        issuer=issuer,
        key=key,
        issued_at=issued_at,
        statement={"sensitive": True, "since": "creation"},
    )
    no_export_proof = issue_historical_proof(
        proof_id=f"proof-no-plaintext-export-{name}-v{version}",
        kind=REQUIRED_PROOF_KINDS[1],
        subject_name=name,
        subject_version=version,
        issuer=issuer,
        key=key,
        issued_at=issued_at,
        statement={"plaintext_export_allowed": False, "ever": False},
    )
    return sensitive_proof, no_export_proof


def verify_proof_against_ring(proof: HistoricalProof, keyring: KeyRing) -> bool:
    """用密钥环中以 ``issuer`` 为标识的密钥校验证明。"""
    if proof.issuer not in keyring:
        return False
    return verify_historical_proof(proof, keyring.get(proof.issuer))
