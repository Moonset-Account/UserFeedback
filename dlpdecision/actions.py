"""候选处置动作与目录生成。

题面规定的三类候选处置：

1. ``quarantine`` —— 隔离附件/资源部分（输出隔离决定、内容标签、引用位置）；
2. ``adopt_body`` —— 采用已批准的等价正文（树内已有的批准正文或外部
   批准候选），替换整个替代正文组或具体正文槽位；
3. ``replace_signed`` —— 以公共副本整体替换签名覆盖组。签名覆盖的组
   只能整体替换，目录不会为其内部部分生成单独隔离/采用动作。

此外，套在附件里的 ``message/rfc822`` 邮件：当其内部存在违规时，除了
进入内部处置外，还提供“整封嵌套邮件作为附件隔离”的动作，供优化器
与内部修复方案比较费用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from .analyze import Analysis, Violation
from .model import (
    ApprovedBody,
    Classification,
    CostConfig,
    DecisionRequest,
    MimePart,
    PublicCopy,
    resolve_required_group,
)
from .references import ReferenceLocation


class ActionKind(str, Enum):
    QUARANTINE = "quarantine"
    ADOPT_BODY = "adopt_body"
    REPLACE_SIGNED = "replace_signed"


@dataclass(frozen=True)
class Action:
    id: str
    kind: ActionKind
    target_uid: str                 # 被整体替换/隔离的节点 uid
    cost: float
    level: Classification           # 驱动该动作的最高违规密级
    reason: str
    carrier_uid: Optional[str] = None       # adopt: 批准载体根 uid
    candidate_id: Optional[str] = None      # 候选 id（ApprovedBody/PublicCopy）
    introduced_uids: tuple[str, ...] = ()  # 动作引入的新部分 uid
    references: tuple[ReferenceLocation, ...] = ()
    affected_clients: tuple[str, ...] = ()
    part_name: Optional[str] = None
    label_tags: tuple[str, ...] = ()

    def summary(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "target_uid": self.target_uid,
            "cost": self.cost,
            "level": self.level.value,
            "reason": self.reason,
            "carrier_uid": self.carrier_uid,
            "candidate_id": self.candidate_id,
            "references": [r.to_dict() for r in self.references],
            "affected_clients": list(self.affected_clients),
            "part_name": self.part_name,
            "tags": list(self.label_tags),
        }


@dataclass
class Catalog:
    actions: list[Action] = field(default_factory=list)
    #: 无法用题面允许的处置覆盖的结构性问题（会导致无解）
    problems: list[str] = field(default_factory=list)
    #: violation uid -> 可覆盖它的动作 target uid 提示（调试用）
    coverage_hint: dict[str, str] = field(default_factory=dict)

    def by_id(self, action_id: str) -> Action:
        for action in self.actions:
            if action.id == action_id:
                return action
        raise KeyError(action_id)


def _affected_clients(violations: list[Violation]) -> tuple[str, ...]:
    names: list[str] = []
    for v in violations:
        for name in v.exposed_by:
            if name not in names:
                names.append(name)
    return tuple(names)


def _refs_union(violations: list[Violation]) -> tuple[ReferenceLocation, ...]:
    seen: set[tuple[str, str, str, str]] = set()
    out: list[ReferenceLocation] = []
    for v in violations:
        for ref in v.reference_locations:
            key = (ref.scope_uid, ref.referrer_uid, ref.token, ref.target_uid or "")
            if key not in seen:
                seen.add(key)
                out.append(ref)
    return tuple(out)


def _approved_carriers_for_group(request: DecisionRequest, group_uid: str) -> list[tuple[str, str, float, Optional[str], tuple[str, ...]]]:
    """返回某正文槽位可用的批准载体：``(carrier_uid, candidate_id, cost, candidate_id?, introduced)``。

    包含树内 ``approved=True`` 的直接子部分（采用成本为 adopt_existing）
    以及 ``ApprovedBody.group_uid == group_uid`` 的外部候选。
    """
    costs = request.costs
    carriers: list[tuple[str, str, float, Optional[str], tuple[str, ...]]] = []
    group = request.tree.find(group_uid)
    if group is not None:
        for child in group.children:
            if child.approved:
                carriers.append(
                    (child.uid, f"tree-approved:{child.uid}", costs.adopt_existing, None, ())
                )
    for candidate in request.approved_bodies:
        if candidate.group_uid == group_uid:
            carriers.append(
                (
                    candidate.uid,
                    candidate.id,
                    candidate.cost if candidate.cost is not None else costs.adopt_candidate,
                    candidate.id,
                    tuple(candidate.levels().keys()),
                )
            )
    return carriers


def build_catalog(request: DecisionRequest, analysis: Analysis) -> Catalog:
    """根据分析结果生成全部合法候选动作（去重、确定性排序）。"""
    catalog = Catalog()
    tree = request.tree
    costs: CostConfig = request.costs
    actions: list[Action] = []
    seen_ids: set[str] = set()

    def add(action: Action) -> None:
        if action.id in seen_ids:
            return
        seen_ids.add(action.id)
        actions.append(action)

    # 预索引：替代组 -> 其直接违规子正文
    alt_groups: dict[str, list[Violation]] = {}
    signed_violations: dict[str, list[Violation]] = {}
    standalone: list[Violation] = []

    for v in analysis.violations:
        if v.signed_unit_id:
            signed_violations.setdefault(v.signed_unit_id, []).append(v)
            continue
        node = tree.get(v.uid)
        parent = node.parent
        if parent is not None and parent.is_alternative and node.is_text_body:
            alt_groups.setdefault(parent.uid, []).append(v)
        else:
            standalone.append(v)

    # 1) 签名覆盖组：只能整体替换
    for unit in analysis.signed_units:
        vs = signed_violations.get(unit.unit_id, [])
        if not vs:
            continue
        copies = [
            pc for pc in request.public_copies
            if pc.signed_unit_uid in (unit.envelope_uid, unit.group_uid, unit.unit_id)
        ]
        if not copies:
            catalog.problems.append(
                f"签名覆盖组 {unit.unit_id}（信封路径 {tree.path_of(unit.envelope_uid)}）"
                f"内存在违规密级 {max(v.level for v in vs).chinese} 内容，"
                f"但未提供公共副本；签名组禁止局部处置，故无合规方案。"
            )
            continue
        top_level = max((v.level for v in vs), key=lambda c: c.rank)
        for pc in copies:
            action_id = f"replace-signed:{unit.unit_id}:{pc.id}"
            add(
                Action(
                    id=action_id,
                    kind=ActionKind.REPLACE_SIGNED,
                    target_uid=unit.envelope_uid,
                    cost=pc.cost if pc.cost is not None else costs.replace_signed,
                    level=top_level,
                    reason=(
                        f"签名覆盖组 {unit.unit_id} 含 {len(vs)} 个超许可部分"
                        f"（最高 {top_level.chinese}），签名完整性要求整组替换为公共副本 "
                        f"{pc.id}"
                    ),
                    carrier_uid=pc.uid,
                    candidate_id=pc.id,
                    introduced_uids=tuple(pc.levels().keys()),
                    references=_refs_union(vs),
                    affected_clients=_affected_clients(vs),
                    part_name=tree.get(unit.envelope_uid).filename,
                    label_tags=tuple(sorted({t for vv in vs for t in vv.tags})),
                )
            )
            catalog.coverage_hint.update({v.uid: unit.envelope_uid for v in vs})

    # 2) 替代正文组：采用已批准等价正文（每个载体一个动作，互斥）
    for group_uid, vs in alt_groups.items():
        carriers = _approved_carriers_for_group(request, group_uid)
        if not carriers:
            catalog.problems.append(
                f"替代正文组 {group_uid}（路径 {tree.path_of(group_uid)}）含 "
                f"{len(vs)} 个超许可正文（最高 {max(v.level for v in vs).chinese}），"
                f"但没有可用的已批准等价正文；按题面只能采用已批准等价正文，故无合规方案。"
            )
            continue
        top_level = max((v.level for v in vs), key=lambda c: c.rank)
        group_path = tree.path_of(group_uid)
        for carrier_uid, cand_id, cost, _cid, introduced in carriers:
            action_id = f"adopt:{group_uid}:{cand_id}"
            carrier_node = tree.find(carrier_uid)
            carrier_mt = carrier_node.media_type if carrier_node else "candidate"
            add(
                Action(
                    id=action_id,
                    kind=ActionKind.ADOPT_BODY,
                    target_uid=group_uid,
                    cost=cost,
                    level=top_level,
                    reason=(
                        f"替代正文组（路径 {group_path}）存在 {top_level.chinese} 正文，"
                        f"采用已批准等价正文载体 {carrier_uid}（{carrier_mt}）整体替换该组"
                    ),
                    carrier_uid=carrier_uid,
                    candidate_id=cand_id,
                    introduced_uids=introduced,
                    references=_refs_union(vs),
                    affected_clients=_affected_clients(vs),
                    label_tags=tuple(sorted({t for vv in vs for t in vv.tags})),
                )
            )
            catalog.coverage_hint.update({v.uid: group_uid for v in vs})

    # 3) 独立违规部分：隔离（附件、内联资源、独立正文槽位的候选替换另计）
    for v in standalone:
        node = tree.get(v.uid)
        # 独立文本正文：若有直接针对该槽位的批准候选，则生成采用动作
        if node.is_text_body:
            slot_carriers = [
                c for c in request.approved_bodies if c.group_uid == v.uid
            ]
            if slot_carriers:
                for cand in slot_carriers:
                    add(
                        Action(
                            id=f"adopt-slot:{v.uid}:{cand.id}",
                            kind=ActionKind.ADOPT_BODY,
                            target_uid=v.uid,
                            cost=cand.cost if cand.cost is not None else costs.adopt_candidate,
                            level=v.level,
                            reason=f"正文槽位 {v.uid}（路径 {v.path}）超许可，采用已批准等价正文 {cand.id}",
                            carrier_uid=cand.uid,
                            candidate_id=cand.id,
                            introduced_uids=tuple(cand.levels().keys()),
                            references=tuple(v.reference_locations),
                            affected_clients=tuple(v.exposed_by),
                            part_name=v.part_name,
                            label_tags=v.tags,
                        )
                    )
                catalog.coverage_hint[v.uid] = v.uid
                continue
            catalog.problems.append(
                f"正文部分 {v.uid}（路径 {v.path}，{v.media_type}，{v.level.chinese}）"
                f"超出收件方许可且没有已批准等价正文候选。"
            )
            continue

        add(
            Action(
                id=f"quarantine:{v.uid}",
                kind=ActionKind.QUARANTINE,
                target_uid=v.uid,
                cost=costs.quarantine,
                level=v.level,
                reason=(
                    f"隔离超许可{'附件' if v.is_attachment else '资源'} "
                    f"{v.uid}（路径 {v.path}，{v.media_type}，{v.level.chinese}）"
                ),
                references=tuple(v.reference_locations),
                affected_clients=tuple(v.exposed_by),
                part_name=v.part_name or node.filename,
                label_tags=v.tags,
            )
        )
        catalog.coverage_hint[v.uid] = v.uid

    # 4) 嵌套邮件附件：即使邮件包装节点自身不违规，只要其子树有违规，
    #    也提供“整封嵌套邮件隔离”的备选处置（客户端可能单独打开它）。
    violation_uids = {v.uid for v in analysis.violations}
    for part in tree.iter_parts():
        if not part.is_message:
            continue
        subtree = {part.uid} | part.descendant_uids()
        inner = [v for v in analysis.violations if v.uid in subtree]
        if not inner:
            continue
        if any(a.kind == ActionKind.QUARANTINE and a.target_uid == part.uid for a in actions):
            continue
        # 若嵌套邮件本身位于某个签名组内，则整封隔离与签名整体替换重叠，
        # 仍生成该动作（搜索会按目标重叠互斥处理），但报告原因注明。
        top_level = max((v.level for v in inner), key=lambda c: c.rank)
        add(
            Action(
                id=f"quarantine-nested-message:{part.uid}",
                kind=ActionKind.QUARANTINE,
                target_uid=part.uid,
                cost=costs.quarantine,
                level=top_level,
                reason=(
                    f"嵌套邮件附件 {part.uid}（路径 {tree.path_of(part.uid)}，"
                    f"{part.filename or 'message/rfc822'}）子树含 {len(inner)} 个违规部分，"
                    f"客户端可能单独打开；整封隔离以移除全部超许可内容"
                ),
                references=_refs_union(inner),
                affected_clients=_affected_clients(inner),
                part_name=part.filename,
                label_tags=tuple(sorted({t for vv in inner for t in vv.tags})),
            )
        )

    # 确定性排序：先按类型再按 id，保证搜索与报告稳定
    order = {
        ActionKind.QUARANTINE: 0,
        ActionKind.ADOPT_BODY: 1,
        ActionKind.REPLACE_SIGNED: 2,
    }
    actions.sort(key=lambda a: (order[a.kind], a.target_uid, a.id))
    catalog.actions = actions
    return catalog
