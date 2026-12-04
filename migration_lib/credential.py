"""最终迁移凭证签发与校验。

:class:`MigrationAuthority` 组合 :class:`~migration_lib.replay.ReplayVerifier`
与防重放台账：

* :meth:`replay` 只做只读回放，返回 :class:`~migration_lib.replay.ReplayReport`；
* :meth:`issue_credential` 先回放；只要报告存在任何拒绝项（旧封套重放、
  同名不同版本、必需用途被收紧丢失、普通导入断证明链、MAC/绑定/互认失败
  等），就抛 :class:`~migration_lib.errors.CredentialRefused`，绝不签出；
* 回放通过后把链上全部封套登记进台账（消费），再用权威密钥对凭证声明
  （含逐跳属性摘要）计算 HMAC，签发 :class:`MigrationCredential`；
* :meth:`verify_credential` 校验凭证 MAC，供最终设备/审计方独立验证。
"""

from __future__ import annotations

import hmac
import itertools
from dataclasses import dataclass, field
from typing import Any, Sequence

from .codec import canonical_bytes
from .errors import CredentialRefused
from .model import KeyRing, TrustRegistry, Device, WrapChannel
from .replay import ReplayLedger, ReplayReport, ReplayVerifier
from .envelope import MigrationChain


@dataclass(frozen=True)
class MigrationCredential:
    """最终迁移凭证：最终设备持有它即可证实整条迁移链的可证属性。"""

    credential_id: str
    chain_id: str
    authority_id: str
    target_device_id: str
    object_name: str
    object_version: int
    source_ref: str
    required_usages: tuple[str, ...]
    final_usages: tuple[str, ...]
    proof_ids: tuple[str, ...]
    proof_kinds: tuple[str, ...]
    hop_claims: tuple[dict[str, Any], ...]
    issued_at: str
    mac: str

    def unsigned_payload(self) -> dict[str, Any]:
        return {
            "credential_id": self.credential_id,
            "chain_id": self.chain_id,
            "authority_id": self.authority_id,
            "target_device_id": self.target_device_id,
            "object_name": self.object_name,
            "object_version": self.object_version,
            "source_ref": self.source_ref,
            "required_usages": list(self.required_usages),
            "final_usages": list(self.final_usages),
            "proof_ids": list(self.proof_ids),
            "proof_kinds": list(self.proof_kinds),
            "hop_claims": list(self.hop_claims),
            "issued_at": self.issued_at,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.unsigned_payload()
        data["mac"] = self.mac
        return data


def compute_credential_mac(credential: MigrationCredential, key: bytes) -> str:
    import hashlib

    return hmac.new(key, canonical_bytes(credential.unsigned_payload()),
                    hashlib.sha256).hexdigest()


class MigrationAuthority:
    """迁移凭证签发权威（本地合成，离线运行）。"""

    def __init__(
        self,
        *,
        authority_id: str,
        signing_key: bytes | str,
        trust: TrustRegistry,
        keyring: KeyRing,
        devices: Sequence[Device],
        channels: Sequence[WrapChannel],
        ledger: ReplayLedger | None = None,
        issued_at: str = "2026-12-05T09:00:00Z",
    ) -> None:
        self.authority_id = authority_id
        self.signing_key = (
            signing_key.encode("utf-8") if isinstance(signing_key, str) else bytes(signing_key)
        )
        self.ledger = ledger or ReplayLedger()
        self.verifier = ReplayVerifier(
            trust=trust,
            keyring=keyring,
            devices=devices,
            channels=channels,
            ledger=self.ledger,
        )
        self.issued_at = issued_at
        self._cred_counter = itertools.count(1)

    def replay(self, chain: MigrationChain) -> ReplayReport:
        """只读回放（不消费台账、不签发）。"""
        return self.verifier.verify(chain)

    def issue_credential(self, chain: MigrationChain) -> MigrationCredential:
        """回放并在全部校验通过后签发凭证；否则抛 :class:`CredentialRefused`。"""
        report = self.verifier.verify(chain)
        if not report.credential_eligible:
            raise CredentialRefused(report.refusals)

        # 成功签发才消费封套，使同一链/旧封套再次签发放行被台账拦截。
        self.ledger.commit_chain(chain)

        proof_kinds = tuple(p.kind for p in chain.source.proofs)
        hop_claims: tuple[dict[str, Any], ...] = tuple(
            {
                "seq": h.seq,
                "envelope_id": h.envelope_id,
                "channel_id": h.channel_id,
                "from_device_id": h.from_device_id,
                "to_device_id": h.to_device_id,
                "template_id": h.template_id,
                "bound_ref": h.bound_ref,
                "carried_usages": list(h.carried_usages),
                "import_kind": h.import_kind,
                "trust_mutual": h.trust_mutual,
                "proofs_inherited": list(h.proofs_inherited),
                "ok": h.ok,
                "verified_claims": h.provable_attributes.get("verified_claims", []),
            }
            for h in report.hops
        )
        credential = MigrationCredential(
            credential_id=f"cred-{self.authority_id}-{next(self._cred_counter):04d}",
            chain_id=chain.chain_id,
            authority_id=self.authority_id,
            target_device_id=chain.target_device_id,
            object_name=chain.source.name,
            object_version=chain.source.version,
            source_ref=report.source_ref,
            required_usages=tuple(sorted(chain.required_usages)),
            final_usages=report.final_usages,
            proof_ids=report.verified_proof_ids,
            proof_kinds=proof_kinds,
            hop_claims=hop_claims,
            issued_at=self.issued_at,
            mac="",
        )
        mac = compute_credential_mac(credential, self.signing_key)
        return MigrationCredential(**{**credential.__dict__, "mac": mac})

    def verify_credential(self, credential: MigrationCredential) -> bool:
        """校验凭证 MAC（凭证声明被篡改即失败）。"""
        if not credential.mac:
            return False
        expected = compute_credential_mac(credential, self.signing_key)
        return hmac.compare_digest(expected, credential.mac)
