"""本地合成数据世界。

用固定的离线设备拓扑、可信域互认关系、封装通道目录、确定性 HMAC 密钥与
两项历史证明构造一个可重复运行的验证场景。所有“密钥”都是合成字节串，
不读取任何凭据、不访问网络。

默认拓扑（代价单位为合成代价点）::

    dom-origin          dom-transit-a       dom-transit-b        dom-target
    dev-origin  ──互认── dev-relay-a ──互认── dev-relay-b ──互认── dev-target
      tpl-origin-hsm      tpl-transit         tpl-transit         tpl-target-app
                                                                   dev-isolated
    dom-isolated / tpl-legacy-hsm（无任何互认边）

通道目录（要点：用途策略 + 接收模板 + 代价）：

* ch-fast           代价4  用途 sign/decrypt/wrap/derive   模板 三个主模板
* ch-secure         代价9  同 ch-fast（被 ch-fast 支配，用于验证代价择优）
* ch-narrow-sign    代价2  仅 sign（无法保留 decrypt，规划剪枝）
* ch-transit-shuttle 代价1  主用途全集，但只接受 tpl-transit
* ch-target-drop    代价6  仅 sign/decrypt，只接受 tpl-target-app
* ch-legacy-broad   代价5  含 export_plaintext 的宽用途，接受全部模板
  （源对象当前权限不含 export_plaintext，交集后不会携带该用途）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .credential import MigrationAuthority
from .envelope import ChainBuilder
from .model import (
    Device,
    KeyObject,
    KeyRing,
    RecipientTemplate,
    TrustDomain,
    TrustRegistry,
    Usage,
    WrapChannel,
)
from .planner import MigrationRequest
from .proofs import issue_required_proofs

PROOF_ISSUER = "auth-origin"
AUTHORITY_ID = "migration-authority-synth"
AUTHORITY_KEY = b"synth-migration-authority-key-0001"
ISSUED_AT = "2026-01-01T00:00:00Z"
CHAIN_CREATED_AT = "2026-12-05T08:00:00Z"


@dataclass
class SyntheticWorld:
    """一个完整的本地合成迁移平台世界。"""

    trust: TrustRegistry
    keyring: KeyRing
    templates: dict[str, RecipientTemplate]
    devices: tuple[Device, ...]
    channels: tuple[WrapChannel, ...]
    proof_issuer: str = PROOF_ISSUER
    authority_id: str = AUTHORITY_ID
    authority_key: bytes = AUTHORITY_KEY
    issued_at: str = ISSUED_AT
    created_at: str = CHAIN_CREATED_AT

    def device(self, device_id: str) -> Device:
        for dev in self.devices:
            if dev.device_id == device_id:
                return dev
        raise KeyError(f"未知设备 {device_id}")

    def channel(self, channel_id: str) -> WrapChannel:
        for ch in self.channels:
            if ch.channel_id == channel_id:
                return ch
        raise KeyError(f"未知通道 {channel_id}")

    def build_source(
        self,
        *,
        name: str = "custody-master-key",
        version: int = 1,
        usages: frozenset[str] | None = None,
        sensitive: bool = True,
        holder_device_id: str = "dev-origin",
        with_proofs: bool = True,
    ) -> KeyObject:
        """构造原对象；默认附带由合成签发者签发的两项历史证明。"""
        if usages is None:
            usages = frozenset({Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE})
        proofs: tuple = ()
        if with_proofs:
            proofs = issue_required_proofs(
                name=name,
                version=version,
                issuer=self.proof_issuer,
                key=self.keyring.get(self.proof_issuer),
                issued_at=self.issued_at,
            )
        return KeyObject(
            name=name,
            version=version,
            sensitive=sensitive,
            usages=frozenset(usages),
            holder_device_id=holder_device_id,
            proofs=tuple(proofs),
        )

    def build_request(
        self,
        *,
        target_device_id: str = "dev-target",
        required_usages: frozenset[str] | None = None,
        source: KeyObject | None = None,
        source_device_id: str | None = None,
        chain_id: str = "default-migration",
        proof_keyring: KeyRing | None = None,
    ) -> MigrationRequest:
        if required_usages is None:
            required_usages = frozenset({Usage.SIGN, Usage.DECRYPT})
        if source is None:
            source = self.build_source()
        return MigrationRequest(
            source=source,
            target_device_id=target_device_id,
            required_usages=frozenset(required_usages),
            devices=self.devices,
            channels=self.channels,
            trust=self.trust,
            source_device_id=source_device_id,
            chain_id=chain_id,
            created_at=self.created_at,
            proof_keyring=proof_keyring if proof_keyring is not None else self.keyring,
        )

    def build_builder(self) -> ChainBuilder:
        return ChainBuilder(self.keyring, self.channels)

    def build_authority(self, ledger=None) -> MigrationAuthority:
        return MigrationAuthority(
            authority_id=self.authority_id,
            signing_key=self.authority_key,
            trust=self.trust,
            keyring=self.keyring,
            devices=self.devices,
            channels=self.channels,
            ledger=ledger,
        )


def build_default_world() -> SyntheticWorld:
    """构造题面场景的默认合成世界（详见模块文档字符串）。"""
    templates = {
        "tpl-origin-hsm": RecipientTemplate("tpl-origin-hsm", "起源 HSM 接收模板", "dom-origin"),
        "tpl-transit": RecipientTemplate("tpl-transit", "离线中转设备模板", "dom-transit-a"),
        "tpl-target-app": RecipientTemplate("tpl-target-app", "目标应用密钥模板", "dom-target"),
        "tpl-legacy-hsm": RecipientTemplate("tpl-legacy-hsm", "遗留 HSM 模板", "dom-isolated"),
    }

    domains = [
        TrustDomain("dom-origin", "起源托管可信域"),
        TrustDomain("dom-transit-a", "中转可信域 A"),
        TrustDomain("dom-transit-b", "中转可信域 B"),
        TrustDomain("dom-target", "目标应用可信域"),
        TrustDomain("dom-isolated", "隔离可信域"),
    ]
    trust = TrustRegistry(
        domains=domains,
        mutual_pairs=[
            ("dom-origin", "dom-transit-a"),
            ("dom-transit-a", "dom-transit-b"),
            ("dom-transit-b", "dom-target"),
        ],
    )

    devices = (
        Device("dev-origin", "dom-origin", "tpl-origin-hsm", "起源托管设备"),
        Device("dev-relay-a", "dom-transit-a", "tpl-transit", "中转设备 A"),
        Device("dev-relay-b", "dom-transit-b", "tpl-transit", "中转设备 B"),
        Device("dev-target", "dom-target", "tpl-target-app", "目标应用设备"),
        Device("dev-isolated", "dom-isolated", "tpl-legacy-hsm", "隔离设备（无互认）"),
    )

    keyring = KeyRing({PROOF_ISSUER: b"synth-key-auth-origin-0001"})

    def seal_key(channel_id: str) -> str:
        key_id = f"seal:{channel_id}"
        keyring.put(key_id, f"synth-seal-{channel_id}-0001".encode("utf-8"))
        return key_id

    main_templates = frozenset(
        {"tpl-origin-hsm", "tpl-transit", "tpl-target-app"}
    )
    broad_usages = frozenset(
        {Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE}
    )

    channels = (
        WrapChannel(
            channel_id="ch-fast", label="高速封装通道",
            allowed_usages=broad_usages,
            recipient_templates=main_templates,
            cost=4, seal_key_id=seal_key("ch-fast"),
        ),
        WrapChannel(
            channel_id="ch-secure", label="高强度密封通道",
            allowed_usages=broad_usages,
            recipient_templates=main_templates,
            cost=9, seal_key_id=seal_key("ch-secure"),
        ),
        WrapChannel(
            channel_id="ch-narrow-sign", label="仅签名窄通道",
            allowed_usages=frozenset({Usage.SIGN}),
            recipient_templates=main_templates,
            cost=2, seal_key_id=seal_key("ch-narrow-sign"),
        ),
        WrapChannel(
            channel_id="ch-transit-shuttle", label="中转摆渡通道（仅中转模板）",
            allowed_usages=broad_usages,
            recipient_templates=frozenset({"tpl-transit"}),
            cost=1, seal_key_id=seal_key("ch-transit-shuttle"),
        ),
        WrapChannel(
            channel_id="ch-target-drop", label="目标投放通道（仅目标模板）",
            allowed_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            recipient_templates=frozenset({"tpl-target-app"}),
            cost=6, seal_key_id=seal_key("ch-target-drop"),
        ),
        WrapChannel(
            channel_id="ch-legacy-broad", label="遗留宽用途通道（含明文导出策略）",
            allowed_usages=frozenset(
                {Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE,
                 Usage.EXPORT_PLAINTEXT}
            ),
            recipient_templates=frozenset(
                {"tpl-origin-hsm", "tpl-transit", "tpl-target-app",
                 "tpl-legacy-hsm"}
            ),
            cost=5, seal_key_id=seal_key("ch-legacy-broad"),
        ),
    )

    return SyntheticWorld(
        trust=trust,
        keyring=keyring,
        templates=templates,
        devices=devices,
        channels=channels,
    )


def build_world_with_topology(
    *,
    domains: Sequence[tuple[str, str]] = (),
    mutual_pairs: Sequence[tuple[str, str]] = (),
    devices: Sequence[Device] = (),
    channels: Sequence[WrapChannel] = (),
    proof_issuer: str = PROOF_ISSUER,
    issuer_key: bytes | str = b"synth-key-auth-origin-0001",
) -> SyntheticWorld:
    """测试辅助：按自定义拓扑构造合成世界（密钥环自动登记签发者与通道密钥）。"""
    trust = TrustRegistry(
        domains=[TrustDomain(did, did) for did, _label in domains],
        mutual_pairs=list(mutual_pairs),
    )
    keyring = KeyRing({proof_issuer: issuer_key})
    for ch in channels:
        if ch.seal_key_id not in keyring:
            keyring.put(ch.seal_key_id, f"synth-seal-{ch.channel_id}-key".encode())
    return SyntheticWorld(
        trust=trust,
        keyring=keyring,
        templates={},
        devices=tuple(devices),
        channels=tuple(channels),
        proof_issuer=proof_issuer,
    )
