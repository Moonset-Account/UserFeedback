"""封装通道封套、导入记录与迁移链。

封套 :class:`Envelope` 是离线设备间携带密钥对象迁移的最小证据单元，
其未签名载荷显式绑定题面要求的三项内容：

* ``source_name`` + ``source_version``：源对象（名称与版本）；
* ``template_id``：接收模板；

此外还携带通道、收发设备、序号、前一封套摘要（哈希链）、nonce、
收紧后的用途集合与敏感标记，并用通道密钥计算 HMAC。

:class:`ImportStep` 把一封套与接收设备的实际导入结果（导入方式、
落地副本、继承到的证明）绑定在一起，供回放库独立复核，而不是轻信
记录中自称的 ``import_kind``。
"""

from __future__ import annotations

import hmac
import itertools
from dataclasses import dataclass, field
from typing import Any, Sequence

from .codec import canonical_bytes, digest_jsonable
from .model import (
    GENESIS_HASH,
    ImportKind,
    KeyObject,
    KeyRing,
    WrapChannel,
)


@dataclass(frozen=True)
class Envelope:
    """一次跳转会产生的封装封套（不可变）。"""

    envelope_id: str
    nonce: str
    seq: int
    channel_id: str
    from_device_id: str
    to_device_id: str
    source_name: str
    source_version: int
    template_id: str
    carried_usages: tuple[str, ...]
    sensitive: bool
    prev_hash: str
    created_at: str
    mac: str = ""

    def unsigned_payload(self) -> dict[str, Any]:
        """参与 MAC 的全部字段（不含 mac 自身）。"""
        return {
            "envelope_id": self.envelope_id,
            "nonce": self.nonce,
            "seq": self.seq,
            "channel_id": self.channel_id,
            "from_device_id": self.from_device_id,
            "to_device_id": self.to_device_id,
            "source_name": self.source_name,
            "source_version": self.source_version,
            "template_id": self.template_id,
            "carried_usages": list(self.carried_usages),
            "sensitive": self.sensitive,
            "prev_hash": self.prev_hash,
            "created_at": self.created_at,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.unsigned_payload()
        data["mac"] = self.mac
        return data


def compute_envelope_mac(envelope: Envelope, key: bytes) -> str:
    return hmac.new(key, canonical_bytes(envelope.unsigned_payload()), "sha256").hexdigest()


def seal_envelope(envelope: Envelope, key: bytes | str) -> Envelope:
    """返回带 MAC 的新封套（原封套不可变）。"""
    secret = key.encode("utf-8") if isinstance(key, str) else key
    mac = compute_envelope_mac(envelope, secret)
    return Envelope(**{**envelope.__dict__, "mac": mac})


def verify_envelope_mac(envelope: Envelope, key: bytes | str) -> bool:
    secret = key.encode("utf-8") if isinstance(key, str) else key
    if not envelope.mac:
        return False
    return hmac.compare_digest(compute_envelope_mac(envelope, secret), envelope.mac)


def envelope_digest(envelope: Envelope) -> str:
    """封套完整摘要（含 MAC），用于下一跳的 ``prev_hash`` 链。"""
    return digest_jsonable(envelope.to_dict())


@dataclass(frozen=True)
class ImportStep:
    """一跳的导入记录：封套 + 接收方导入方式 + 落地对象。"""

    seq: int
    envelope: Envelope
    import_kind: str
    replica: KeyObject
    received_proofs: tuple[Any, ...] = field(default_factory=tuple)
    recorded_at: str = ""


@dataclass(frozen=True)
class MigrationChain:
    """一条完整迁移链：源对象 + 目标设备 + 必需用途 + 逐跳导入记录。"""

    chain_id: str
    source: KeyObject
    target_device_id: str
    required_usages: frozenset[str]
    steps: tuple[ImportStep, ...]
    created_at: str = ""

    def hop_count(self) -> int:
        return len(self.steps)


class ChainBuilder:
    """按规划结果实例化可回放的 :class:`MigrationChain`。

    每个规划跳都会生成带哈希链、确定性 nonce 与通道 MAC 的封套，并构造
    一次“受信导入”记录：落地副本继承源对象的两项历史证明（逐字复制）。
    故障场景测试可直接用 :func:`seal_envelope` 与 dataclass 构造器改写链。
    """

    def __init__(
        self,
        keyring: KeyRing,
        channels: Sequence[WrapChannel],
        *,
        nonce_prefix: str = "nonce",
    ) -> None:
        self.keyring = keyring
        self._channels = {c.channel_id: c for c in channels}
        self._counter = itertools.count(1)
        self.nonce_prefix = nonce_prefix

    def _channel_key(self, channel_id: str) -> bytes:
        channel = self._channels[channel_id]
        return self.keyring.get(channel.seal_key_id)

    def build_chain(
        self,
        *,
        chain_id: str,
        source: KeyObject,
        target_device_id: str,
        required_usages: frozenset[str],
        hops: Sequence[Any],
        created_at: str = "2026-12-05T08:00:00Z",
    ) -> MigrationChain:
        """把规划跳（需具备 PlannedHop 的字段）物化为迁移链。"""
        steps: list[ImportStep] = []
        prev_hash = GENESIS_HASH
        for hop in hops:
            seq = hop.seq
            channel = self._channels[hop.channel_id]
            envelope_id = f"{chain_id}/env-{seq:02d}"
            nonce = f"{chain_id}/{self.nonce_prefix}-{seq:02d}-{next(self._counter)}"
            unsigned = Envelope(
                envelope_id=envelope_id,
                nonce=nonce,
                seq=seq,
                channel_id=hop.channel_id,
                from_device_id=hop.from_device_id,
                to_device_id=hop.to_device_id,
                source_name=source.name,
                source_version=source.version,
                template_id=hop.template_id,
                carried_usages=tuple(sorted(hop.carried_usages)),
                sensitive=bool(source.sensitive),
                prev_hash=prev_hash,
                created_at=created_at,
            )
            envelope = seal_envelope(unsigned, self._channel_key(hop.channel_id))
            # 受信导入：落地副本保持同一对象身份与收紧后的用途，
            # 历史证明逐字继承。
            replica = KeyObject(
                name=source.name,
                version=source.version,
                sensitive=True,
                usages=frozenset(envelope.carried_usages),
                holder_device_id=hop.to_device_id,
                proofs=source.proofs,
            )
            steps.append(
                ImportStep(
                    seq=seq,
                    envelope=envelope,
                    import_kind=ImportKind.TRUSTED,
                    replica=replica,
                    received_proofs=source.proofs,
                    recorded_at=created_at,
                )
            )
            prev_hash = envelope_digest(envelope)

        return MigrationChain(
            chain_id=chain_id,
            source=source,
            target_device_id=target_device_id,
            required_usages=frozenset(required_usages),
            steps=tuple(steps),
            created_at=created_at,
        )
