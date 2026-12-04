"""迁移规划器。

规划问题形式化：

* 节点状态为 ``(当前设备, 当前权限用途集合)``；
* 一条候选跳 ``A -> B`` 使用通道 ``C`` 当且仅当：
  1. A、B 所属可信域双方互认（同域或显式互认对）；
  2. B 的接收模板属于 ``C.recipient_templates``；
  3. 收紧后用途 ``U' = U ∩ C.allowed_usages`` 仍包含目标应用必需用途
     ``R``（用途只会收紧，丢掉的必需用途不可恢复，因此不满足的边直接剪枝）；
* 边代价为 ``C.cost``，目标是到达目标设备且 ``R ⊆ U`` 的最小总代价链；
* 所有规划跳都按“受信导入”实例化（三绑定 + 互认齐备），因此两项历史
  证明沿链继承；任何不满足凭证条件的世界都返回 ``feasible=False`` 与诊断。

Dijkstra 在 ``(cost, hop_count)`` 字典序下取最优，保证总代价最低、
同代价时跳数最少，并以确定性的插入次序打破残余平局。
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import NoFeasibleChain
from .model import (
    ImportKind,
    KeyObject,
    KeyRing,
    ObjectRef,
    TrustRegistry,
    Usage,
    Device,
    WrapChannel,
    REQUIRED_PROOF_KINDS,
    PROOF_NO_PLAINTEXT_EXPORT,
    PROOF_SENSITIVE_SINCE_CREATION,
)
from .proofs import verify_proof_against_ring


@dataclass(frozen=True)
class MigrationRequest:
    """规划输入（题面所列输入的聚合）。"""

    source: KeyObject
    target_device_id: str
    required_usages: frozenset[str]
    devices: tuple[Device, ...]
    channels: tuple[WrapChannel, ...]
    trust: TrustRegistry
    source_device_id: str | None = None
    chain_id: str = "migration-chain"
    created_at: str = "2026-12-05T08:00:00Z"
    # 可选：提供后规划阶段即校验历史证明 MAC（回放阶段会再校验一次）。
    proof_keyring: KeyRing | None = None


@dataclass(frozen=True)
class PlannedHop:
    """规划出的一跳及其逐跳可证属性（期望/待回放核验的声明）。"""

    seq: int
    from_device_id: str
    to_device_id: str
    channel_id: str
    template_id: str
    carried_usages: frozenset[str]
    cost: int
    provable_attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class MigrationPlan:
    """规划结果。"""

    request: MigrationRequest
    feasible: bool
    hops: tuple[PlannedHop, ...] = ()
    total_cost: int = 0
    min_cost: int | None = None
    diagnostics: tuple[str, ...] = ()
    source_ref: ObjectRef | None = None

    @property
    def hop_count(self) -> int:
        return len(self.hops)

    def require_feasible(self) -> "MigrationPlan":
        if not self.feasible:
            raise NoFeasibleChain(
                "不存在满足全部约束且可签出最终凭证的迁移链",
                diagnostics=self.diagnostics,
            )
        return self

    def materialize(self, builder: Any) -> Any:
        """用 :class:`~migration_lib.envelope.ChainBuilder` 实例化为迁移链。"""
        if not self.feasible:
            self.require_feasible()
        return builder.build_chain(
            chain_id=self.request.chain_id,
            source=self.request.source,
            target_device_id=self.request.target_device_id,
            required_usages=self.request.required_usages,
            hops=self.hops,
            created_at=self.request.created_at,
        )

    def hops_as_table(self) -> list[dict[str, Any]]:
        """返回便于打印/存档的逐跳属性表。"""
        return [dict(h.provable_attributes) for h in self.hops]


def _check_source_proofs(req: MigrationRequest, diagnostics: list[str]) -> None:
    source = req.source
    if not source.sensitive:
        diagnostics.append(
            f"源对象 {source.name}@{source.version} 的 sensitive 标记为 False，"
            "无法证明自生成以来一直敏感"
        )
    if Usage.EXPORT_PLAINTEXT in source.usages:
        diagnostics.append(
            f"源对象当前权限包含 {Usage.EXPORT_PLAINTEXT}，与"
            f"“{PROOF_NO_PLAINTEXT_EXPORT}”历史证明矛盾"
        )

    by_kind: dict[str, list[Any]] = {}
    for proof in source.proofs:
        by_kind.setdefault(proof.kind, []).append(proof)

    for kind in REQUIRED_PROOF_KINDS:
        proofs = by_kind.get(kind, [])
        if not proofs:
            diagnostics.append(f"缺少必需历史证明: {kind}")
            continue
        if len(proofs) > 1:
            diagnostics.append(f"历史证明 {kind} 存在 {len(proofs)} 份，应恰好一份")
        proof = proofs[0]
        if proof.ref() != source.ref():
            diagnostics.append(
                f"证明 {proof.proof_id} 主体为 {proof.ref()}，"
                f"与源对象 {source.ref()} 不一致（同名不同版本/对象）"
            )
        if kind == PROOF_SENSITIVE_SINCE_CREATION and proof.statement.get("sensitive") is not True:
            diagnostics.append(f"证明 {proof.proof_id} 未声明 sensitive=True")
        if kind == PROOF_NO_PLAINTEXT_EXPORT and proof.statement.get("plaintext_export_allowed") is not False:
            diagnostics.append(
                f"证明 {proof.proof_id} 未声明 plaintext_export_allowed=False"
            )
        if req.proof_keyring is not None and not verify_proof_against_ring(proof, req.proof_keyring):
            diagnostics.append(f"历史证明 {proof.proof_id} 的 MAC 校验失败或缺少签发密钥")


def _build_hop_attributes(
    seq: int,
    src: Device,
    dst: Device,
    channel: WrapChannel,
    before: frozenset[str],
    after: frozenset[str],
    required: frozenset[str],
    source: KeyObject,
) -> dict[str, Any]:
    tightened_away = sorted(before - after)
    return {
        "seq": seq,
        "hop": f"{src.device_id} -> {dst.device_id}",
        "from_device_id": src.device_id,
        "to_device_id": dst.device_id,
        "channel_id": channel.channel_id,
        "channel_label": channel.label,
        "cost": channel.cost,
        "binding": {
            "source_name": source.name,
            "source_version": source.version,
            "template_id": dst.template_id,
        },
        "trust": {
            "from_domain": src.domain_id,
            "to_domain": dst.domain_id,
            "mutual_recognition": True,
        },
        "permissions_before": sorted(before),
        "channel_allowed_usages": sorted(channel.allowed_usages),
        "permissions_after": sorted(after),
        "tightened_away": tightened_away,
        "required_usages": sorted(required),
        "required_usages_retained": sorted(required & after),
        "sensitive_preserved": bool(source.sensitive),
        "import_kind": ImportKind.TRUSTED,
        "proofs_inherited": list(source.proof_ids()),
        "provable_attributes": [
            "envelope_binds_source_object_name",
            "envelope_binds_source_version",
            "envelope_binds_recipient_template",
            "domains_mutually_recognized",
            "copy_only_tightens_permissions",
            "channel_usage_policy_respected",
            "required_target_usages_preserved",
            "sensitive_identity_continuous",
            "two_historical_proofs_inherited",
        ],
    }


def _trust_reachable(
    src_id: str,
    dst_id: str,
    devices: Mapping[str, Device],
    trust: TrustRegistry,
) -> bool:
    """忽略通道/模板，仅看互认图上设备是否连通。"""
    if src_id == dst_id:
        return True
    seen = {src_id}
    stack = [src_id]
    while stack:
        cur = stack.pop()
        cur_dev = devices[cur]
        for other_id, other in devices.items():
            if other_id in seen:
                continue
            if trust.mutually_recognize_devices(cur_dev, other):
                if other_id == dst_id:
                    return True
                seen.add(other_id)
                stack.append(other_id)
    return False


def plan_migration(request: MigrationRequest) -> MigrationPlan:
    """计算最低代价的凭证级迁移链；不可行时返回 ``feasible=False``。"""
    diagnostics: list[str] = []
    devices = {d.device_id: d for d in request.devices}
    channels = tuple(request.channels)
    source = request.source
    source_ref = source.ref()

    src_id = request.source_device_id or source.holder_device_id
    dst_id = request.target_device_id
    required = frozenset(request.required_usages)

    if src_id not in devices:
        diagnostics.append(f"源设备 {src_id!r} 不在设备清单中")
    if dst_id not in devices:
        diagnostics.append(f"目标设备 {dst_id!r} 不在设备清单中")
    if not channels:
        diagnostics.append("未提供任何封装通道")
    unknown_channels = [c.channel_id for c in channels if c.cost < 0]
    if unknown_channels:
        diagnostics.append(f"通道代价非法: {unknown_channels}")

    # 源对象与两项证明的硬性前提（无论路径是否存在都要检查）。
    _check_source_proofs(request, diagnostics)

    if diagnostics:
        return MigrationPlan(
            request=request,
            feasible=False,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
            source_ref=source_ref,
        )

    assert src_id in devices and dst_id in devices  # 上面已拦截

    # 零跳：源设备即目标设备。
    if src_id == dst_id:
        if required <= source.usages:
            return MigrationPlan(
                request=request,
                feasible=True,
                hops=(),
                total_cost=0,
                min_cost=0,
                source_ref=source_ref,
                diagnostics=("零跳迁移：源设备即目标设备",),
            )
        diagnostics.append(
            f"零跳迁移但源权限 {sorted(source.usages)} 不覆盖必需用途 "
            f"{sorted(required)}"
        )
        return MigrationPlan(
            request=request,
            feasible=False,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
            source_ref=source_ref,
        )

    # Dijkstra：状态 (device, usages)，最优准则 (cost, hop_count)。
    best: dict[tuple[str, frozenset[str]], tuple[int, int]] = {
        (src_id, source.usages): (0, 0)
    }
    tie_counter = itertools.count()
    heap: list[tuple[int, int, int, str, frozenset[str], tuple[PlannedHop, ...]]] = [
        (0, 0, next(tie_counter), src_id, source.usages, ())
    ]
    goal_path: tuple[PlannedHop, ...] | None = None
    goal_key: tuple[int, int] | None = None

    while heap:
        cost, hop_count, _tie, dev_id, usages, path = heapq.heappop(heap)
        if best.get((dev_id, usages)) != (cost, hop_count):
            continue
        if dev_id == dst_id and required <= usages:
            goal_path = path
            goal_key = (cost, hop_count)
            break

        src_dev = devices[dev_id]
        for channel in channels:
            for dst_dev in request.devices:
                if dst_dev.device_id == dev_id:
                    continue
                if not request.trust.mutually_recognize_devices(src_dev, dst_dev):
                    continue
                if not channel.accepts_template(dst_dev.template_id):
                    continue
                new_usages = frozenset(usages & channel.allowed_usages)
                if not required <= new_usages:
                    # 中途收紧会丢掉必需用途，且后续只能继续收紧。
                    continue
                new_cost = cost + channel.cost
                new_hops = hop_count + 1
                state = (dst_dev.device_id, new_usages)
                if (new_cost, new_hops) >= best.get(state, (10**18, 10**18)):
                    continue
                hop = PlannedHop(
                    seq=len(path) + 1,
                    from_device_id=src_dev.device_id,
                    to_device_id=dst_dev.device_id,
                    channel_id=channel.channel_id,
                    template_id=dst_dev.template_id,
                    carried_usages=new_usages,
                    cost=channel.cost,
                    provable_attributes=_build_hop_attributes(
                        len(path) + 1,
                        src_dev,
                        dst_dev,
                        channel,
                        usages,
                        new_usages,
                        required,
                        source,
                    ),
                )
                best[state] = (new_cost, new_hops)
                heapq.heappush(
                    heap,
                    (new_cost, new_hops, next(tie_counter),
                     dst_dev.device_id, new_usages, path + (hop,)),
                )

    if goal_path is None or goal_key is None:
        if not _trust_reachable(src_id, dst_id, devices, request.trust):
            diagnostics.append(
                f"可信域互认图中不存在 {src_id} -> {dst_id} 的互认路径，"
                "任何跳都无法构成受信导入链"
            )
        else:
            diagnostics.append(
                "互认图虽连通，但没有任何通道组合能同时满足接收模板匹配、"
                "通道允许用途覆盖且全程保留必需用途 "
                f"{sorted(required)}（复制只能收紧，丢掉即不可恢复）"
            )
        return MigrationPlan(
            request=request,
            feasible=False,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
            source_ref=source_ref,
        )

    total_cost = goal_key[0]
    return MigrationPlan(
        request=request,
        feasible=True,
        hops=goal_path,
        total_cost=total_cost,
        min_cost=total_cost,
        source_ref=source_ref,
        diagnostics=(),
    )
