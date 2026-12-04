"""迁移链回放库。

:class:`ReplayVerifier` 对一条 :class:`~migration_lib.envelope.MigrationChain`
逐跳独立复核，**不采信记录中自称的结论**：

1. 封套 MAC 是否由通道登记密钥签发；通道/设备是否在册；
2. 封套三绑定是否与链上当前对象一致（源对象名称、版本、接收模板）；
3. 收发设备所属可信域是否双方互认；
4. 封套/nonce 是否在防重放台账中出现过（旧封套重放、nonce 复用、链内重复）；
5. 序号连续、``prev_hash`` 哈希链完整；
6. 携带用途 ⊆ 跳前用途（复制只收紧）且 ⊆ 通道允许用途，且全程保留
   目标应用必需用途；敏感标记不得被降级；
7. 导入方式与证明继承是否名副其实：普通导入必然打断历史证明链
   （即使 ``replica.sensitive=True``）；自称受信导入但互认/绑定不成立、
   或继承的证明与源两项证明不一致，同样拒绝。

所有失败都会结构化收集为 :class:`Refusal`（而不是遇到第一个就中断），
因此“重放 + 版本不符 + 用途丢失”等交错故障可以在一份报告中同时看到。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from .envelope import (
    Envelope,
    MigrationChain,
    envelope_digest,
    verify_envelope_mac,
)
from .model import (
    GENESIS_HASH,
    ImportKind,
    KeyObject,
    KeyRing,
    RefusalCode,
    TrustRegistry,
    Device,
    WrapChannel,
    REQUIRED_PROOF_KINDS,
)
from .proofs import verify_proof_against_ring


# ---------------------------------------------------------------------------
# 结构化拒绝
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Refusal:
    """一条校验拒绝记录。"""

    code: RefusalCode
    message: str
    seq: int | None = None
    envelope_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "message": self.message,
            "seq": self.seq,
            "envelope_id": self.envelope_id,
            "details": self.details,
        }


# ---------------------------------------------------------------------------
# 防重放台账
# ---------------------------------------------------------------------------


class ReplayLedger:
    """已消费封套/nonce 的本地台账（模拟平台防重放存储）。

    * :meth:`check` 只做查询，不改变台账——供只读回放使用；
    * :meth:`record` / :meth:`commit_chain` 在凭证成功签发后登记，
      之后同一封套或同一 nonce 再次出现即判定为旧封套重放。
    * 可 :meth:`snapshot` / :meth:`from_snapshot` 序列化，模拟台账持久化。
    """

    def __init__(
        self,
        seen_envelope_ids: Sequence[str] | None = None,
        seen_nonces: Sequence[str] | None = None,
    ) -> None:
        self.seen_envelope_ids: set[str] = set(seen_envelope_ids or ())
        self.seen_nonces: set[str] = set(seen_nonces or ())

    def check(self, envelope: Envelope) -> list[Refusal]:
        out: list[Refusal] = []
        if envelope.envelope_id in self.seen_envelope_ids:
            out.append(
                Refusal(
                    RefusalCode.ENVELOPE_REPLAYED,
                    f"封套 {envelope.envelope_id} 已在先前迁移会话中消费，"
                    "属于旧封套重放",
                    seq=envelope.seq,
                    envelope_id=envelope.envelope_id,
                )
            )
        if envelope.nonce in self.seen_nonces:
            out.append(
                Refusal(
                    RefusalCode.NONCE_REUSED,
                    f"封套 nonce {envelope.nonce} 已被使用，禁止重放",
                    seq=envelope.seq,
                    envelope_id=envelope.envelope_id,
                )
            )
        return out

    def record(self, envelope: Envelope) -> None:
        self.seen_envelope_ids.add(envelope.envelope_id)
        self.seen_nonces.add(envelope.nonce)

    def commit_chain(self, chain: MigrationChain) -> None:
        for step in chain.steps:
            self.record(step.envelope)

    def snapshot(self) -> dict[str, list[str]]:
        return {
            "seen_envelope_ids": sorted(self.seen_envelope_ids),
            "seen_nonces": sorted(self.seen_nonces),
        }

    @classmethod
    def from_snapshot(cls, data: dict[str, Sequence[str]]) -> "ReplayLedger":
        return cls(
            seen_envelope_ids=data.get("seen_envelope_ids", ()),
            seen_nonces=data.get("seen_nonces", ()),
        )


# ---------------------------------------------------------------------------
# 逐跳证明属性与回放报告
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HopAttestation:
    """单跳回放核验结果及其可证属性。"""

    seq: int
    envelope_id: str
    channel_id: str
    from_device_id: str
    to_device_id: str
    template_id: str
    bound_ref: str
    carried_usages: tuple[str, ...]
    import_kind: str
    trust_mutual: bool
    checks: dict[str, bool]
    proofs_inherited: tuple[str, ...]
    refusal_codes: tuple[str, ...]
    ok: bool
    provable_attributes: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "envelope_id": self.envelope_id,
            "channel_id": self.channel_id,
            "from_device_id": self.from_device_id,
            "to_device_id": self.to_device_id,
            "template_id": self.template_id,
            "bound_ref": self.bound_ref,
            "carried_usages": list(self.carried_usages),
            "import_kind": self.import_kind,
            "trust_mutual": self.trust_mutual,
            "checks": dict(self.checks),
            "proofs_inherited": list(self.proofs_inherited),
            "refusal_codes": list(self.refusal_codes),
            "ok": self.ok,
            "provable_attributes": self.provable_attributes,
        }


@dataclass(frozen=True)
class ReplayReport:
    """整条链的回放报告。"""

    chain_id: str
    ok: bool
    hops: tuple[HopAttestation, ...]
    refusals: tuple[Refusal, ...]
    source_ref: str
    final_device_id: str | None
    final_usages: tuple[str, ...]
    verified_proof_ids: tuple[str, ...]
    required_usages: tuple[str, ...]

    def codes(self) -> list[str]:
        return [r.code.value for r in self.refusals]

    def has_code(self, code: RefusalCode | str) -> bool:
        target = code.value if isinstance(code, RefusalCode) else str(code)
        return target in self.codes()

    @property
    def credential_eligible(self) -> bool:
        """无任何拒绝项且两项历史证明齐备有效时才可签发凭证。"""
        return self.ok

    def to_dict(self) -> dict[str, Any]:
        return {
            "chain_id": self.chain_id,
            "ok": self.ok,
            "credential_eligible": self.credential_eligible,
            "source_ref": self.source_ref,
            "final_device_id": self.final_device_id,
            "final_usages": list(self.final_usages),
            "required_usages": list(self.required_usages),
            "verified_proof_ids": list(self.verified_proof_ids),
            "hops": [h.to_dict() for h in self.hops],
            "refusals": [r.to_dict() for r in self.refusals],
        }


# ---------------------------------------------------------------------------
# 回放校验器
# ---------------------------------------------------------------------------


class ReplayVerifier:
    """迁移链回放与防御性校验器。

    :param trust: 可信域注册表
    :param keyring: 通道封套密钥与证明签发者密钥环
    :param devices: 参与迁移的设备清单
    :param channels: 封装通道目录
    :param ledger: 可选防重放台账（跨多次回放共享）
    """

    def __init__(
        self,
        *,
        trust: TrustRegistry,
        keyring: KeyRing,
        devices: Sequence[Device],
        channels: Sequence[WrapChannel],
        ledger: ReplayLedger | None = None,
    ) -> None:
        self.trust = trust
        self.keyring = keyring
        self.devices: dict[str, Device] = {d.device_id: d for d in devices}
        self.channels: dict[str, WrapChannel] = {c.channel_id: c for c in channels}
        self.ledger = ledger or ReplayLedger()

    # -- 源对象 / 历史证明级检查 ------------------------------------------

    def _check_source_proofs(
        self, chain: MigrationChain, refusals: list[Refusal]
    ) -> tuple[str, ...]:
        source = chain.source
        if not source.sensitive:
            refusals.append(
                Refusal(
                    RefusalCode.SOURCE_NOT_SENSITIVE,
                    f"源对象 {source.ref()} 的 sensitive=False，"
                    "无法证明自生成以来一直敏感",
                )
            )
        if "export_plaintext" in source.usages:
            refusals.append(
                Refusal(
                    RefusalCode.PROOF_CONTRADICTION,
                    f"源对象 {source.ref()} 当前权限含 export_plaintext，"
                    "与“从未允许明文导出”证明直接矛盾",
                )
            )

        verified_ids: list[str] = []
        by_kind: dict[str, list[Any]] = {}
        for proof in source.proofs:
            by_kind.setdefault(proof.kind, []).append(proof)

        for kind in REQUIRED_PROOF_KINDS:
            proofs = by_kind.get(kind, [])
            if not proofs:
                refusals.append(
                    Refusal(
                        RefusalCode.PROOF_KIND_MISSING,
                        f"源对象缺少必需历史证明: {kind}",
                    )
                )
                continue
            proof = proofs[0]
            proof_ok = True

            if proof.ref() != source.ref():
                proof_ok = False
                refusals.append(
                    Refusal(
                        RefusalCode.PROOF_SUBJECT_MISMATCH,
                        f"证明 {proof.proof_id} 绑定主体 {proof.ref()} 与源对象 "
                        f"{source.ref()} 不一致",
                        details={"proof_ref": str(proof.ref()),
                                 "source_ref": str(source.ref())},
                    )
                )

            if proof.issuer not in self.keyring:
                proof_ok = False
                refusals.append(
                    Refusal(
                        RefusalCode.PROOF_MAC_INVALID,
                        f"证明 {proof.proof_id} 的签发者 {proof.issuer} 不在本地密钥环",
                        details={"proof_id": proof.proof_id},
                    )
                )
            elif not verify_proof_against_ring(proof, self.keyring):
                proof_ok = False
                refusals.append(
                    Refusal(
                        RefusalCode.PROOF_MAC_INVALID,
                        f"历史证明 {proof.proof_id} MAC 校验失败（被篡改或密钥不匹配）",
                        details={"proof_id": proof.proof_id},
                    )
                )

            if kind == "sensitive_since_creation":
                statement_ok = proof.statement.get("sensitive") is True
            else:
                statement_ok = proof.statement.get("plaintext_export_allowed") is False
            if not statement_ok:
                proof_ok = False
                refusals.append(
                    Refusal(
                        RefusalCode.PROOF_STATEMENT_INVALID,
                        f"证明 {proof.proof_id} 的声明内容不符合 {kind} 的要求",
                        details={"proof_id": proof.proof_id,
                                 "statement": dict(proof.statement)},
                    )
                )

            if proof_ok:
                verified_ids.append(proof.proof_id)
        return tuple(verified_ids)

    # -- 主入口 ------------------------------------------------------------

    def verify(self, chain: MigrationChain) -> ReplayReport:
        refusals: list[Refusal] = []
        hop_attestations: list[HopAttestation] = []
        source = chain.source
        expected_ref = source.ref()
        required = frozenset(chain.required_usages)

        verified_proof_ids = self._check_source_proofs(chain, refusals)

        # 零跳链：源设备即目标设备，没有封套可回放。
        if not chain.steps:
            final_device = source.holder_device_id
            if chain.target_device_id != source.holder_device_id:
                refusals.append(
                    Refusal(
                        RefusalCode.UNKNOWN,
                        f"零跳链目标设备 {chain.target_device_id} 与源对象持有设备 "
                        f"{source.holder_device_id} 不一致",
                    )
                )
            if not required <= source.usages:
                refusals.append(
                    Refusal(
                        RefusalCode.REQUIRED_USAGE_DROPPED,
                        f"零跳源权限 {sorted(source.usages)} 不覆盖必需用途 "
                        f"{sorted(required)}",
                    )
                )
            return ReplayReport(
                chain_id=chain.chain_id,
                ok=not refusals,
                hops=(),
                refusals=tuple(refusals),
                source_ref=str(expected_ref),
                final_device_id=final_device,
                final_usages=tuple(sorted(source.usages)),
                verified_proof_ids=verified_proof_ids,
                required_usages=tuple(sorted(required)),
            )

        expected_prev = GENESIS_HASH
        prev_usages = frozenset(source.usages)
        seen_env_ids: set[str] = set()
        seen_nonces: set[str] = set()
        final_object: KeyObject = source

        for index, step in enumerate(chain.steps, start=1):
            env = step.envelope
            hop_refusals: list[Refusal] = []
            seq = step.seq

            def add(code: RefusalCode, message: str, **details: Any) -> None:
                hop_refusals.append(
                    Refusal(code, message, seq=seq, envelope_id=env.envelope_id,
                            details=details)
                )

            # 1) 序号
            if seq != index:
                add(RefusalCode.SEQUENCE_MISMATCH,
                    f"导入记录序号 {seq} 与链上位置 {index} 不符")
            if env.seq != seq:
                add(RefusalCode.SEQUENCE_MISMATCH,
                    f"封套序号 {env.seq} 与导入记录序号 {seq} 不符")

            # 2) 通道 / 设备在册
            channel = self.channels.get(env.channel_id)
            if channel is None:
                add(RefusalCode.ENVELOPE_UNKNOWN_CHANNEL,
                    f"封套引用了未登记通道 {env.channel_id}")
            src_dev = self.devices.get(env.from_device_id)
            dst_dev = self.devices.get(env.to_device_id)
            if src_dev is None:
                add(RefusalCode.SOURCE_DEVICE_UNKNOWN,
                    f"封套源设备 {env.from_device_id} 未登记")
            if dst_dev is None:
                add(RefusalCode.RECIPIENT_DEVICE_UNKNOWN,
                    f"封套接收设备 {env.to_device_id} 未登记")

            # 3) 封套 MAC
            mac_ok = False
            if channel is not None:
                if channel.seal_key_id not in self.keyring:
                    add(RefusalCode.ENVELOPE_UNKNOWN_SEAL_KEY,
                        f"通道 {channel.channel_id} 的封套密钥 "
                        f"{channel.seal_key_id} 不在密钥环")
                else:
                    mac_ok = verify_envelope_mac(env, self.keyring.get(channel.seal_key_id))
                    if not mac_ok:
                        add(RefusalCode.ENVELOPE_MAC_INVALID,
                            "封套 HMAC 校验失败：封套被篡改或使用了错误密钥")

            # 4) 三绑定：源对象名称 / 版本 / 接收模板
            name_ok = env.source_name == expected_ref.name
            version_ok = env.source_version == expected_ref.version
            if not name_ok:
                add(RefusalCode.NAME_MISMATCH,
                    f"封套绑定源对象名 {env.source_name!r} 与链上对象 "
                    f"{expected_ref.name!r} 不一致（同名不同对象）",
                    expected=expected_ref.name, actual=env.source_name)
            if not version_ok:
                add(RefusalCode.VERSION_MISMATCH,
                    f"封套绑定版本 v{env.source_version} 与链上当前版本 "
                    f"v{expected_ref.version} 不一致（同名不同版本）",
                    expected=expected_ref.version, actual=env.source_version)

            template_ok = False
            template_accepted = False
            if dst_dev is not None:
                template_ok = env.template_id == dst_dev.template_id
                if not template_ok:
                    add(RefusalCode.TEMPLATE_MISMATCH,
                        f"封套绑定模板 {env.template_id!r} 与接收设备 "
                        f"{dst_dev.device_id} 注册模板 {dst_dev.template_id!r} 不一致",
                        expected=dst_dev.template_id, actual=env.template_id)
                if channel is not None:
                    template_accepted = channel.accepts_template(env.template_id)
                    if not template_accepted:
                        add(RefusalCode.TEMPLATE_NOT_ACCEPTED_BY_CHANNEL,
                            f"通道 {channel.channel_id} 不接受接收模板 "
                            f"{env.template_id!r}",
                            allowed=sorted(channel.recipient_templates))

            # 5) 双方互认
            trust_mutual = False
            if src_dev is not None and dst_dev is not None:
                trust_mutual = self.trust.mutually_recognize_devices(src_dev, dst_dev)
                if not trust_mutual:
                    add(RefusalCode.TRUST_NOT_MUTUAL,
                        f"源域 {src_dev.domain_id} 与接收域 {dst_dev.domain_id} "
                        "未登记互认，不构成受信导入")

            # 6) 防重放：共享台账 + 链内重复
            for ledger_refusal in self.ledger.check(env):
                hop_refusals.append(ledger_refusal)
            if env.envelope_id in seen_env_ids:
                add(RefusalCode.ENVELOPE_REPLAYED,
                    f"封套 id {env.envelope_id} 在本链中重复出现")
            if env.nonce in seen_nonces:
                add(RefusalCode.NONCE_REUSED,
                    f"nonce {env.nonce} 在本链中重复出现")
            seen_env_ids.add(env.envelope_id)
            seen_nonces.add(env.nonce)

            # 7) 哈希链
            linkage_ok = env.prev_hash == expected_prev
            if not linkage_ok:
                add(RefusalCode.PREV_HASH_MISMATCH,
                    "封套 prev_hash 与前一封套摘要不衔接（链被重排/替换/插入）",
                    expected_prefix=expected_prev[:16], actual_prefix=env.prev_hash[:16])

            # 8) 用途收紧与通道策略、必需用途保留
            carried = frozenset(env.carried_usages)
            policy_ok = True
            if channel is not None:
                illegal = sorted(u for u in env.carried_usages
                                 if not channel.allows_usage(u))
                if illegal:
                    policy_ok = False
                    add(RefusalCode.USAGE_NOT_ALLOWED_BY_CHANNEL,
                        f"封套携带的用途 {illegal} 超出通道 "
                        f"{channel.channel_id} 允许范围 "
                        f"{sorted(channel.allowed_usages)}")
            else:
                policy_ok = False

            tightening_ok = carried <= prev_usages
            if not tightening_ok:
                widened = sorted(carried - prev_usages)
                add(RefusalCode.PERMISSION_WIDENED,
                    f"本跳权限 {sorted(carried)} 相对跳前 {sorted(prev_usages)} "
                    f"出现放宽 {widened}；复制只允许收紧",
                    widened=widened)

            required_retained = required <= carried
            if not required_retained:
                lost = sorted(required - carried)
                add(RefusalCode.REQUIRED_USAGE_DROPPED,
                    f"中途收紧丢失目标应用必需用途 {lost}；"
                    "后续复制只能继续收紧，该链不能兼容目标应用",
                    lost=lost, required=sorted(required), carried=sorted(carried))

            # 9) 敏感标记不得降级；导入落地状态必须与封套一致
            sensitive_ok = bool(env.sensitive) and bool(step.replica.sensitive)
            if not sensitive_ok:
                add(RefusalCode.SENSITIVITY_DOWNGRADED,
                    "封套或落地副本的 sensitive 标记为 False，"
                    "敏感连续性中断")
            state_ok = (
                step.replica.name == source.name
                and step.replica.version == source.version
                and step.replica.usages == carried
                and step.replica.holder_device_id == env.to_device_id
            )
            if not state_ok:
                add(RefusalCode.IMPORT_STATE_MISMATCH,
                    "导入记录中的落地对象身份/用途/持有设备与封套不一致",
                    replica={
                        "name": step.replica.name,
                        "version": step.replica.version,
                        "usages": sorted(step.replica.usages),
                        "holder": step.replica.holder_device_id,
                    })

            # 10) 证明继承判定（核心防御）
            binding_trust_ok = (
                mac_ok
                and channel is not None
                and name_ok
                and version_ok
                and template_ok
                and template_accepted
                and trust_mutual
                and state_ok
            )
            inherited_ids: tuple[str, ...] = ()
            if step.import_kind == ImportKind.TRUSTED:
                if binding_trust_ok:
                    received = {p.proof_id: p for p in step.replica.proofs}
                    source_map = {p.proof_id: p for p in source.proofs}
                    same_set = set(received) == set(source_map)
                    same_content = same_set and all(
                        received[pid].mac == source_map[pid].mac
                        and received[pid].kind == source_map[pid].kind
                        and received[pid].subject_name == source_map[pid].subject_name
                        and received[pid].subject_version == source_map[pid].subject_version
                        for pid in source_map
                    )
                    if same_content:
                        inherited_ids = tuple(source.proof_ids())
                    else:
                        add(RefusalCode.PROOF_INHERITANCE_MISMATCH,
                            "受信导入记录继承的证明与源对象两项历史证明不一致")
                        add(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN,
                            "历史证明链在第 "
                            f"{seq} 跳未能完整继承")
                else:
                    add(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN,
                        f"第 {seq} 跳自称受信导入，但互认/三绑定/MAC/落地状态"
                        "条件不成立，依法不能继承历史证明")
            elif step.import_kind == ImportKind.ORDINARY:
                if step.replica.proofs or step.received_proofs:
                    add(RefusalCode.ORDINARY_IMPORT_CLAIMS_PROOFS,
                        "普通导入记录携带了历史证明；普通导入不应继承任何证明")
                # 即使 replica.sensitive=True 也无济于事：标记可自填，
                # 历史证明已经丢失。
                add(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN,
                    f"第 {seq} 跳为普通导入：即使 sensitive=True 也丢失两项"
                    "历史证明，最终设备无法证实敏感连续性与无明文导出史")
            else:
                add(RefusalCode.UNKNOWN,
                    f"第 {seq} 跳导入方式未知: {step.import_kind!r}")

            hop_ok = not hop_refusals
            checks = {
                "envelope_mac_valid": mac_ok,
                "channel_registered": channel is not None,
                "source_name_binding": name_ok,
                "source_version_binding": version_ok,
                "template_binding": template_ok,
                "template_accepted_by_channel": template_accepted,
                "domains_mutually_recognized": trust_mutual,
                "not_replayed_in_ledger": not any(
                    r.code in (RefusalCode.ENVELOPE_REPLAYED, RefusalCode.NONCE_REUSED)
                    and r.envelope_id == env.envelope_id
                    for r in hop_refusals
                ),
                "sequence_contiguous": seq == index and env.seq == seq,
                "prev_hash_linked": linkage_ok,
                "usage_within_channel_policy": policy_ok,
                "permissions_only_tightened": tightening_ok,
                "required_usages_retained": required_retained,
                "sensitive_preserved": sensitive_ok,
                "import_state_matches_envelope": state_ok,
                "proofs_inherited": bool(inherited_ids),
            }
            attestation = HopAttestation(
                seq=seq,
                envelope_id=env.envelope_id,
                channel_id=env.channel_id,
                from_device_id=env.from_device_id,
                to_device_id=env.to_device_id,
                template_id=env.template_id,
                bound_ref=f"{env.source_name}@v{env.source_version}",
                carried_usages=tuple(sorted(carried)),
                import_kind=step.import_kind,
                trust_mutual=trust_mutual,
                checks=checks,
                proofs_inherited=inherited_ids,
                refusal_codes=tuple(r.code.value for r in hop_refusals),
                ok=hop_ok,
                provable_attributes={
                    "seq": seq,
                    "hop": f"{env.from_device_id} -> {env.to_device_id}",
                    "channel_id": env.channel_id,
                    "bound_source_ref": f"{env.source_name}@v{env.source_version}",
                    "bound_template_id": env.template_id,
                    "trust": {"from_domain": src_dev.domain_id if src_dev else None,
                              "to_domain": dst_dev.domain_id if dst_dev else None,
                              "mutual_recognition": trust_mutual},
                    "carried_usages": list(sorted(carried)),
                    "required_usages_retained": sorted(required & carried),
                    "sensitive": env.sensitive,
                    "import_kind": step.import_kind,
                    "proofs_inherited": list(inherited_ids),
                    "verified_claims": [
                        claim for claim, passed in checks.items() if passed
                    ],
                    "failed_claims": [
                        claim for claim, passed in checks.items() if not passed
                    ],
                },
            )
            hop_attestations.append(attestation)
            refusals.extend(hop_refusals)

            # 以链上自述状态推进哈希链与权限基线，使后续跳仍可独立校验。
            expected_prev = envelope_digest(env)
            prev_usages = carried
            final_object = step.replica

        # 链目标与末跳接收设备一致。
        last_env = chain.steps[-1].envelope
        if chain.target_device_id != last_env.to_device_id:
            refusals.append(
                Refusal(
                    RefusalCode.UNKNOWN,
                    f"链声明目标 {chain.target_device_id} 与末跳接收设备 "
                    f"{last_env.to_device_id} 不一致",
                    seq=len(chain.steps),
                    envelope_id=last_env.envelope_id,
                )
            )

        return ReplayReport(
            chain_id=chain.chain_id,
            ok=not refusals,
            hops=tuple(hop_attestations),
            refusals=tuple(refusals),
            source_ref=str(expected_ref),
            final_device_id=last_env.to_device_id,
            final_usages=tuple(sorted(final_object.usages)),
            verified_proof_ids=tuple(verified_proof_ids),
            required_usages=tuple(sorted(required)),
        )
