"""迁移规划与回放的领域模型。

设计要点（与题面逐条对应）：

* :class:`KeyObject` 持有稳定身份 ``(name, version)``、当前权限用途集合
  ``usages``、敏感标记 ``sensitive`` 以及两项历史证明 ``proofs``。
  迁移复制保持 ``(name, version)`` 不变——封套绑定的正是这个源对象版本；
  “同名不同版本”即封套绑定的 ``(name, version)`` 与链上当前对象不一致。
* 权限迁移只允许收紧：每跳后的 ``usages`` 必须是跳前集合与通道允许用途
  的交集（或其子集）。
* :class:`TrustRegistry` 表达“设备可信域”及域间互认关系；同域默认可互认，
  跨域必须显式登记双向互认。
* :class:`WrapChannel` 是封装通道策略：允许的用途、接收模板集合与代价。
* :class:`KeyRing` 是本地合成密钥环（仅用于离线 HMAC 完整性校验）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping

from .codec import sha256_hex

# ---------------------------------------------------------------------------
# 标准用途常量（用途集合均为字符串，库不限制自定义用途，但以下为平台内置）
# ---------------------------------------------------------------------------


class Usage:
    """平台内置的密钥用途。"""

    SIGN = "sign"                    # 签名
    DECRYPT = "decrypt"              # 解密
    WRAP = "wrap"                    # 封装其他密钥
    DERIVE = "derive"                # 派生
    EXPORT_PLAINTEXT = "export_plaintext"  # 明文导出（被历史证明禁止）

    ALL: frozenset[str] = frozenset(
        {SIGN, DECRYPT, WRAP, DERIVE, EXPORT_PLAINTEXT}
    )


# ---------------------------------------------------------------------------
# 历史证明种类
# ---------------------------------------------------------------------------

PROOF_SENSITIVE_SINCE_CREATION = "sensitive_since_creation"
"""证明一：对象自生成起即为敏感对象，且迁移全程未被降级。"""

PROOF_NO_PLAINTEXT_EXPORT = "no_plaintext_export"
"""证明二：对象从未被允许明文导出。"""

REQUIRED_PROOF_KINDS: tuple[str, ...] = (
    PROOF_SENSITIVE_SINCE_CREATION,
    PROOF_NO_PLAINTEXT_EXPORT,
)


class ImportKind:
    """导入方式。"""

    TRUSTED = "trusted"      # 受信导入：互认 + 封套三绑定，可继承证明
    ORDINARY = "ordinary"    # 普通导入：即使 sensitive=True 也丢失历史证明


class RefusalCode(str, Enum):
    """回放/签发阶段的结构化拒绝原因码。"""

    UNKNOWN = "UNKNOWN"
    # 封套本身完整性 / 格式
    ENVELOPE_MAC_INVALID = "ENVELOPE_MAC_INVALID"
    ENVELOPE_UNKNOWN_CHANNEL = "ENVELOPE_UNKNOWN_CHANNEL"
    ENVELOPE_UNKNOWN_SEAL_KEY = "ENVELOPE_UNKNOWN_SEAL_KEY"
    ENVELOPE_MALFORMED = "ENVELOPE_MALFORMED"
    # 重放 / 链序
    ENVELOPE_REPLAYED = "ENVELOPE_REPLAYED"
    NONCE_REUSED = "NONCE_REUSED"
    SEQUENCE_MISMATCH = "SEQUENCE_MISMATCH"
    PREV_HASH_MISMATCH = "PREV_HASH_MISMATCH"
    # 三绑定
    NAME_MISMATCH = "NAME_MISMATCH"
    VERSION_MISMATCH = "VERSION_MISMATCH"
    TEMPLATE_MISMATCH = "TEMPLATE_MISMATCH"
    TEMPLATE_NOT_ACCEPTED_BY_CHANNEL = "TEMPLATE_NOT_ACCEPTED_BY_CHANNEL"
    RECIPIENT_DEVICE_UNKNOWN = "RECIPIENT_DEVICE_UNKNOWN"
    SOURCE_DEVICE_UNKNOWN = "SOURCE_DEVICE_UNKNOWN"
    # 信任
    TRUST_NOT_MUTUAL = "TRUST_NOT_MUTUAL"
    # 权限收紧 / 用途兼容
    USAGE_NOT_ALLOWED_BY_CHANNEL = "USAGE_NOT_ALLOWED_BY_CHANNEL"
    PERMISSION_WIDENED = "PERMISSION_WIDENED"
    REQUIRED_USAGE_DROPPED = "REQUIRED_USAGE_DROPPED"
    SENSITIVITY_DOWNGRADED = "SENSITIVITY_DOWNGRADED"
    IMPORT_STATE_MISMATCH = "IMPORT_STATE_MISMATCH"
    # 历史证明
    PROOF_KIND_MISSING = "PROOF_KIND_MISSING"
    PROOF_MAC_INVALID = "PROOF_MAC_INVALID"
    PROOF_SUBJECT_MISMATCH = "PROOF_SUBJECT_MISMATCH"
    PROOF_STATEMENT_INVALID = "PROOF_STATEMENT_INVALID"
    PROOF_CONTRADICTION = "PROOF_CONTRADICTION"
    PROOF_INHERITANCE_MISMATCH = "PROOF_INHERITANCE_MISMATCH"
    HISTORY_PROOF_CHAIN_BROKEN = "HISTORY_PROOF_CHAIN_BROKEN"
    ORDINARY_IMPORT_CLAIMS_PROOFS = "ORDINARY_IMPORT_CLAIMS_PROOFS"
    # 源对象
    SOURCE_NOT_SENSITIVE = "SOURCE_NOT_SENSITIVE"
    CHAIN_EMPTY = "CHAIN_EMPTY"


# 链首 prev_hash 的固定 Genesis 摘要。
GENESIS_HASH = sha256_hex(b"migration-lib/chain-genesis/v1")


# ---------------------------------------------------------------------------
# 身份与证明
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ObjectRef:
    """密钥对象的稳定身份：名称 + 版本。"""

    name: str
    version: int

    def __str__(self) -> str:  # pragma: no cover - 展示用
        return f"{self.name}@v{self.version}"


@dataclass(frozen=True)
class HistoricalProof:
    """一项历史证明（本地合成 HMAC 签名）。

    ``statement`` 为证明声明，例如
    ``{"sensitive": True, "since": "creation"}`` 或
    ``{"plaintext_export_allowed": False}``。
    """

    proof_id: str
    kind: str
    subject_name: str
    subject_version: int
    issuer: str
    issued_at: str
    statement: Mapping[str, Any] = field(default_factory=dict)
    mac: str = ""

    def ref(self) -> ObjectRef:
        return ObjectRef(self.subject_name, self.subject_version)


@dataclass(frozen=True)
class KeyObject:
    """被迁移的密钥对象。

    ``usages`` 是当前权限用途集合；``proofs`` 是附着在对象上的两项历史证明
    （受信导入后逐跳原样继承，普通导入后为空元组）。
    """

    name: str
    version: int
    sensitive: bool
    usages: frozenset[str]
    holder_device_id: str
    proofs: tuple[HistoricalProof, ...] = ()

    def ref(self) -> ObjectRef:
        return ObjectRef(self.name, self.version)

    def proof_by_kind(self, kind: str) -> HistoricalProof | None:
        for proof in self.proofs:
            if proof.kind == kind:
                return proof
        return None

    def proof_ids(self) -> tuple[str, ...]:
        return tuple(p.proof_id for p in self.proofs)


# ---------------------------------------------------------------------------
# 设备、可信域、接收模板、通道
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecipientTemplate:
    """接收模板：接收设备按模板实例化封套/导入策略。"""

    template_id: str
    label: str = ""
    domain_id: str = ""


@dataclass(frozen=True)
class TrustDomain:
    """设备可信域。"""

    domain_id: str
    label: str = ""


@dataclass(frozen=True)
class Device:
    """离线设备：属于一个可信域，并注册一个接收模板。"""

    device_id: str
    domain_id: str
    template_id: str
    label: str = ""


class TrustRegistry:
    """可信域注册表与互认策略。

    * 同一 ``domain_id`` 内的设备默认互认；
    * 跨域互认必须通过 :meth:`add_mutual` 显式登记（登记是对称的）。
    """

    def __init__(
        self,
        domains: Iterable[TrustDomain] = (),
        mutual_pairs: Iterable[tuple[str, str]] = (),
    ) -> None:
        self.domains: dict[str, TrustDomain] = {d.domain_id: d for d in domains}
        self._mutual: set[frozenset[str]] = set()
        for a, b in mutual_pairs:
            self.add_mutual(a, b)

    def add_domain(self, domain: TrustDomain) -> None:
        self.domains[domain.domain_id] = domain

    def add_mutual(self, domain_a: str, domain_b: str) -> None:
        """登记两个可信域之间的双向互认。"""
        if domain_a == domain_b:
            return
        self._mutual.add(frozenset((domain_a, domain_b)))

    def is_mutual(self, domain_a: str, domain_b: str) -> bool:
        """两个可信域是否互认（同域视为互认）。"""
        if not domain_a or not domain_b:
            return False
        if domain_a == domain_b:
            return True
        return frozenset((domain_a, domain_b)) in self._mutual

    def mutually_recognize_devices(self, device_a: Device, device_b: Device) -> bool:
        return self.is_mutual(device_a.domain_id, device_b.domain_id)

    def mutual_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(tuple(sorted(p)) for p in sorted(self._mutual, key=lambda s: tuple(sorted(s))))


@dataclass(frozen=True)
class WrapChannel:
    """一条封装通道策略。

    :param channel_id: 通道唯一标识
    :param allowed_usages: 该通道允许封装/携带的用途
    :param recipient_templates: 该通道接受的接收模板集合
    :param cost: 单跳代价（非负整数，总代价为各跳之和）
    :param seal_key_id: 封套 HMAC 密钥在 :class:`KeyRing` 中的标识
    """

    channel_id: str
    allowed_usages: frozenset[str]
    recipient_templates: frozenset[str]
    cost: int
    label: str = ""
    seal_key_id: str = "channel-seal"

    def __post_init__(self) -> None:
        if self.cost < 0:
            raise ValueError(f"通道 {self.channel_id} 代价不能为负")

    def accepts_template(self, template_id: str) -> bool:
        return template_id in self.recipient_templates

    def allows_usage(self, usage: str) -> bool:
        return usage in self.allowed_usages


class KeyRing:
    """本地合成密钥环：``key_id -> 密钥字节``。

    离线合成验证使用固定随机/确定性字节；不读取任何凭据文件、不联网。
    """

    def __init__(self, keys: Mapping[str, bytes | str] | None = None) -> None:
        self._keys: dict[str, bytes] = {}
        if keys:
            for key_id, secret in keys.items():
                self.put(key_id, secret)

    def put(self, key_id: str, secret: bytes | str) -> None:
        self._keys[key_id] = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)

    def get(self, key_id: str) -> bytes:
        try:
            return self._keys[key_id]
        except KeyError as exc:
            raise KeyError(f"密钥环中缺少密钥: {key_id}") from exc

    def __contains__(self, key_id: object) -> bool:
        return key_id in self._keys

    def key_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._keys))
