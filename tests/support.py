"""测试共用引导与故障注入工具。

运行测试时本文件所在目录与仓库根目录都会被加入 ``sys.path``，
保证无论以何种方式调用 unittest 都能导入 ``migration_lib``。
"""

from __future__ import annotations

import dataclasses
import os
import sys
from typing import Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import migration_lib as ml  # noqa: E402
from migration_lib import (  # noqa: E402
    ChainBuilder,
    Device,
    ImportKind,
    KeyObject,
    KeyRing,
    MigrationChain,
    ReplayLedger,
    TrustRegistry,
    Usage,
    WrapChannel,
    build_default_world,
    build_world_with_topology,
    issue_required_proofs,
    seal_envelope,
)


# ---------------------------------------------------------------------------
# 小型定制世界
# ---------------------------------------------------------------------------


def make_two_device_world(
    *,
    required: frozenset[str] | None = None,
    source_usages: frozenset[str] | None = None,
    channel_cost: int = 3,
    channel_usages: frozenset[str] | None = None,
    channel_templates: frozenset[str] | None = None,
    trust: bool = True,
    source_version: int = 1,
    source_sensitive: bool = True,
    proofs: bool = True,
    name: str = "toy-key",
):
    """构造 A(域 da, 模板 tpl-a) -> B(域 db, 模板 tpl-b) 的两设备世界。"""
    required = required or frozenset({Usage.SIGN, Usage.DECRYPT})
    source_usages = source_usages or frozenset(
        {Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE}
    )
    channel_usages = channel_usages or frozenset(
        {Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE}
    )
    channel_templates = channel_templates or frozenset({"tpl-a", "tpl-b"})

    mutual = [("da", "db")] if trust else []
    world = build_world_with_topology(
        domains=[("da", "域 A"), ("db", "域 B")],
        mutual_pairs=mutual,
        devices=[
            Device("dev-a", "da", "tpl-a", "源设备"),
            Device("dev-b", "db", "tpl-b", "目标设备"),
        ],
        channels=[
            WrapChannel(
                channel_id="ch-main",
                label="主通道",
                allowed_usages=channel_usages,
                recipient_templates=channel_templates,
                cost=channel_cost,
                seal_key_id="seal:ch-main",
            ),
            WrapChannel(
                channel_id="ch-cheap-sign",
                label="廉价仅签名通道",
                allowed_usages=frozenset({Usage.SIGN}),
                recipient_templates=frozenset({"tpl-b"}),
                cost=1,
                seal_key_id="seal:ch-cheap-sign",
            ),
        ],
        proof_issuer="auth-toy",
        issuer_key=b"toy-issuer-key",
    )
    # build_world_with_topology 已为通道登记 seal_key_id（这里显式确认）。
    source_proofs = ()
    if proofs:
        source_proofs = issue_required_proofs(
            name=name,
            version=source_version,
            issuer="auth-toy",
            key=b"toy-issuer-key",
            issued_at="2026-02-01T00:00:00Z",
        )
    source = KeyObject(
        name=name,
        version=source_version,
        sensitive=source_sensitive,
        usages=frozenset(source_usages),
        holder_device_id="dev-a",
        proofs=tuple(source_proofs),
    )
    request = ml.MigrationRequest(
        source=source,
        target_device_id="dev-b",
        required_usages=frozenset(required),
        devices=world.devices,
        channels=world.channels,
        trust=world.trust,
        chain_id="toy-chain",
        created_at="2026-02-02T00:00:00Z",
        proof_keyring=world.keyring,
    )
    return world, request


def build_good_chain(world, request, *, chain_id: str | None = None) -> MigrationChain:
    plan = ml.plan_migration(request)
    assert plan.feasible, f"测试前置：规划应可行，诊断={plan.diagnostics}"
    builder = ChainBuilder(world.keyring, world.channels)
    if chain_id is not None:
        request = dataclasses.replace(request, chain_id=chain_id)
    return plan.materialize(builder)


# ---------------------------------------------------------------------------
# 故障注入：所有改写都保持“其余字段自洽”，以便精确命中目标拒绝码
# ---------------------------------------------------------------------------


def _replace_step(chain: MigrationChain, seq: int, **step_kwargs) -> MigrationChain:
    steps = list(chain.steps)
    idx = next(i for i, s in enumerate(steps) if s.seq == seq)
    steps[idx] = dataclasses.replace(steps[idx], **step_kwargs)
    return dataclasses.replace(chain, steps=tuple(steps))


def _replace_envelope(
    chain: MigrationChain,
    seq: int,
    keyring: KeyRing,
    channels: Sequence[WrapChannel],
    **env_kwargs,
) -> MigrationChain:
    """替换某跳封套字段并重新计算 MAC（模拟持有通道密钥的旧封套/伪造件）。"""
    steps = list(chain.steps)
    idx = next(i for i, s in enumerate(steps) if s.seq == seq)
    step = steps[idx]
    channel = next(c for c in channels if c.channel_id == step.envelope.channel_id)
    new_env_unsigned = dataclasses.replace(step.envelope, mac="", **env_kwargs)
    new_env = seal_envelope(new_env_unsigned, keyring.get(channel.seal_key_id))
    steps[idx] = dataclasses.replace(step, envelope=new_env)
    return dataclasses.replace(chain, steps=tuple(steps))


def inject_version_mismatch(chain, world, seq: int = 1, new_version: int = 2):
    """同名不同版本：封套绑定另一版本，但 MAC 合法（旧版本封套被挪用）。"""
    return _replace_envelope(
        chain, seq, world.keyring, world.channels,
        source_version=new_version,
    )


def inject_name_mismatch(chain, world, seq: int = 1, new_name: str = "other-key"):
    return _replace_envelope(
        chain, seq, world.keyring, world.channels,
        source_name=new_name,
    )


def inject_usage_drop(chain, world, seq: int = 1, dropped: Sequence[str] = ("decrypt",)):
    """中途收紧掉必需用途：封套与落地副本同步收窄并重新密封。"""
    step = next(s for s in chain.steps if s.seq == seq)
    carried = tuple(u for u in step.envelope.carried_usages if u not in dropped)
    new_chain = _replace_envelope(
        chain, seq, world.keyring, world.channels, carried_usages=carried,
    )
    # 同步落地副本，使 IMPORT_STATE_MISMATCH 不干扰目标码断言。
    new_step = next(s for s in new_chain.steps if s.seq == seq)
    new_replica = dataclasses.replace(
        new_step.replica, usages=frozenset(carried)
    )
    return _replace_step(new_chain, seq, replica=new_replica)


def inject_ordinary_import(chain, seq: int = 1, *, sensitive_flag: bool = True):
    """把某跳改成普通导入：落地副本可自填 sensitive=True，但证明清空。"""
    step = next(s for s in chain.steps if s.seq == seq)
    new_replica = dataclasses.replace(
        step.replica,
        sensitive=sensitive_flag,
        proofs=(),
    )
    return _replace_step(
        chain, seq,
        import_kind=ImportKind.ORDINARY,
        replica=new_replica,
        received_proofs=(),
    )


def inject_tampered_mac(chain, seq: int = 1):
    """篡改封套一个绑定字段但不重算 MAC。"""
    step = next(s for s in chain.steps if s.seq == seq)
    tampered = dataclasses.replace(step.envelope, template_id="tpl-tampered")
    return _replace_step(chain, seq, envelope=tampered)


def fresh_authority(world, ledger: ReplayLedger | None = None):
    return world.build_authority(ledger=ledger)
