"""离线决策求解器：在所有合法动作组合中寻找费用最低的合规外发结构。

搜索是穷尽的（输入为离线解析的单封 MIME 树，规模有限）：枚举动作目录的
兼容子集（同一方案内动作目标子树不得重叠，因此同组的多个载体/副本选项
天然互斥），对每个“能覆盖全部违规”的子集实际应用变换并复核
（C1 分级合规 + C2 每个客户端可读已批准必需正文），按
``(总费用, 动作数, 动作 id 字典序)`` 取最优。因此结果是目录与约束下的
全局最优，而不是贪心启发式。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from .actions import Action, ActionKind, Catalog, build_catalog
from .analyze import Analysis, analyze
from .model import Classification, DecisionRequest, MimeTree, resolve_required_group
from .transform import OutboundMessage, Verification, apply_actions, verify_outbound


@dataclass(frozen=True)
class QuarantineDecision:
    """一条隔离决定：隔离了哪个部分、关联什么标签、引用位置在哪。"""

    action_id: str
    target_uid: str
    target_path: str
    part_name: Optional[str]
    media_type: str
    level: Classification
    tags: tuple[str, ...]
    reason: str
    cost: float
    reference_locations: tuple = ()          # list[ReferenceLocation]
    affected_clients: tuple[str, ...] = ()
    is_nested_message: bool = False
    part_class: str = "other"                # nested-message / attachment / inline-resource / body-part

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "target_uid": self.target_uid,
            "target_path": self.target_path,
            "part_name": self.part_name,
            "media_type": self.media_type,
            "level": self.level.value,
            "level_chinese": self.level.chinese,
            "tags": list(self.tags),
            "reason": self.reason,
            "reference_locations": [r.to_dict() for r in self.reference_locations],
            "affected_clients": list(self.affected_clients),
            "cost": self.cost,
            "is_nested_message": self.is_nested_message,
            "part_class": self.part_class,
        }


@dataclass(frozen=True)
class AdoptionDecision:
    action_id: str
    target_uid: str
    target_path: str
    carrier_uid: str
    carrier_media_type: str
    carrier_level: Classification
    candidate_id: Optional[str]
    cost: float
    reason: str
    readable_by: tuple[str, ...]
    not_readable_by: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "target_uid": self.target_uid,
            "target_path": self.target_path,
            "carrier_uid": self.carrier_uid,
            "carrier_media_type": self.carrier_media_type,
            "carrier_level": self.carrier_level.value,
            "candidate_id": self.candidate_id,
            "cost": self.cost,
            "reason": self.reason,
            "readable_by": list(self.readable_by),
            "not_readable_by": list(self.not_readable_by),
        }


@dataclass(frozen=True)
class SignedReplacementDecision:
    action_id: str
    unit_id: str
    envelope_uid: str
    envelope_path: str
    copy_id: str
    carrier_uid: str
    cost: float
    reason: str
    affected_clients: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "unit_id": self.unit_id,
            "envelope_uid": self.envelope_uid,
            "envelope_path": self.envelope_path,
            "copy_id": self.copy_id,
            "carrier_uid": self.carrier_uid,
            "cost": self.cost,
            "reason": self.reason,
            "affected_clients": list(self.affected_clients),
        }


@dataclass
class Plan:
    actions: tuple[Action, ...]
    cost: float
    quarantine_decisions: list[QuarantineDecision] = field(default_factory=list)
    adoption_decisions: list[AdoptionDecision] = field(default_factory=list)
    signed_replacements: list[SignedReplacementDecision] = field(default_factory=list)
    verification: Optional[Verification] = None
    outbound: Optional[OutboundMessage] = None

    @property
    def action_ids(self) -> tuple[str, ...]:
        return tuple(a.id for a in self.actions)

    def to_summary(self) -> "PlanSummary":
        return PlanSummary(
            cost=self.cost,
            action_ids=self.action_ids,
            kinds=tuple(a.kind.value for a in self.actions),
            n_quarantine=len(self.quarantine_decisions),
            n_adopt=len(self.adoption_decisions),
            n_replace_signed=len(self.signed_replacements),
        )


@dataclass(frozen=True)
class PlanSummary:
    cost: float
    action_ids: tuple[str, ...]
    kinds: tuple[str, ...]
    n_quarantine: int
    n_adopt: int
    n_replace_signed: int


@dataclass
class DecisionResult:
    feasible: bool
    analysis: Analysis
    catalog: Catalog
    optimal: Optional[Plan] = None
    ranked_plans: list[PlanSummary] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    required_group_uid: str = ""

    # 便捷透传
    @property
    def ceiling(self) -> Classification:
        return self.analysis.ceiling

    @property
    def quarantine_decisions(self) -> list[QuarantineDecision]:
        return self.optimal.quarantine_decisions if self.optimal else []

    @property
    def adoption_decisions(self) -> list[AdoptionDecision]:
        return self.optimal.adoption_decisions if self.optimal else []

    @property
    def signed_replacements(self) -> list[SignedReplacementDecision]:
        return self.optimal.signed_replacements if self.optimal else []

    @property
    def outbound_tree(self) -> Optional[MimeTree]:
        return self.optimal.outbound.tree if self.optimal and self.optimal.outbound else None

    def to_dict(self) -> dict:
        from .report import result_to_dict

        return result_to_dict(self)


def _pairwise_compatible(request: DecisionRequest, chosen: list[Action], candidate: Action) -> bool:
    for existing in chosen:
        if _overlap(request.tree, existing.target_uid, candidate.target_uid):
            return False
    return True


def _overlap(tree: MimeTree, a: str, b: str) -> bool:
    return tree.is_ancestor(a, b) or tree.is_ancestor(b, a)


def _covers_all_violations(tree: MimeTree, violation_uids: list[str], chosen: list[Action]) -> bool:
    targets = [a.target_uid for a in chosen]
    for uid in violation_uids:
        if not any(tree.is_ancestor(t, uid) for t in targets):
            return False
    return True


def _plan_key(plan: Plan) -> tuple[float, int, tuple[str, ...]]:
    return (round(plan.cost, 9), len(plan.actions), tuple(sorted(plan.action_ids)))


def _build_decisions(
    request: DecisionRequest,
    analysis: Analysis,
    plan: Plan,
    verification: Verification,
) -> None:
    tree = request.tree
    readability = verification.readability

    for action in plan.actions:
        target_path = tree.path_of(action.target_uid) if tree.has(action.target_uid) else action.target_uid
        if action.kind is ActionKind.QUARANTINE:
            node = tree.find(action.target_uid)
            if node is not None and node.is_message:
                part_class = "nested-message"
            elif node is not None and node.is_attachment:
                part_class = "attachment"
            elif node is not None and node.is_inline_resource:
                part_class = "inline-resource"
            elif node is not None and node.is_text_body:
                part_class = "body-part"
            else:
                part_class = "other"
            plan.quarantine_decisions.append(
                QuarantineDecision(
                    action_id=action.id,
                    target_uid=action.target_uid,
                    target_path=target_path,
                    part_name=action.part_name or (node.filename if node else None),
                    media_type=(node.media_type if node else "unknown"),
                    level=action.level,
                    tags=action.label_tags,
                    reason=action.reason,
                    reference_locations=action.references,
                    affected_clients=action.affected_clients,
                    cost=action.cost,
                    is_nested_message=bool(node and node.is_message),
                    part_class=part_class,
                )
            )
        elif action.kind is ActionKind.ADOPT_BODY:
            carrier_node = None
            if plan.outbound is not None and action.carrier_uid:
                carrier_node = plan.outbound.tree.find(action.carrier_uid)
            if carrier_node is None and tree.has(action.carrier_uid or ""):
                carrier_node = tree.get(action.carrier_uid or "")
            if plan.outbound is not None and action.carrier_uid in plan.outbound.levels:
                carrier_level = plan.outbound.levels[action.carrier_uid]
            elif action.carrier_uid:
                carrier_level = request.level_for(action.carrier_uid)
            else:
                carrier_level = Classification.PUBLIC
            readable = tuple(
                name for name, r in readability.items() if r.readable
            )
            not_readable = tuple(
                name for name, r in readability.items() if not r.readable
            )
            plan.adoption_decisions.append(
                AdoptionDecision(
                    action_id=action.id,
                    target_uid=action.target_uid,
                    target_path=target_path,
                    carrier_uid=action.carrier_uid or "",
                    carrier_media_type=(carrier_node.media_type if carrier_node else "candidate"),
                    carrier_level=carrier_level,
                    candidate_id=action.candidate_id,
                    cost=action.cost,
                    reason=action.reason,
                    readable_by=readable,
                    not_readable_by=not_readable,
                )
            )
        elif action.kind is ActionKind.REPLACE_SIGNED:
            unit = next(
                (u for u in analysis.signed_units if u.envelope_uid == action.target_uid),
                None,
            )
            plan.signed_replacements.append(
                SignedReplacementDecision(
                    action_id=action.id,
                    unit_id=unit.unit_id if unit else f"signed:{action.target_uid}",
                    envelope_uid=action.target_uid,
                    envelope_path=target_path,
                    copy_id=action.candidate_id or "",
                    carrier_uid=action.carrier_uid or "",
                    cost=action.cost,
                    reason=action.reason,
                    affected_clients=action.affected_clients,
                )
            )


def solve(request: DecisionRequest) -> DecisionResult:
    started = time.perf_counter()
    analysis = analyze(request)
    catalog = build_catalog(request, analysis)
    required_group = resolve_required_group(request)

    violation_uids = [v.uid for v in analysis.violations]
    actions = catalog.actions

    feasible_plans: list[Plan] = []
    stats = {
        "catalog_actions": len(actions),
        "violations": len(analysis.violations),
        "signed_units": len(analysis.signed_units),
        "subsets_visited": 0,
        "compatible_subsets": 0,
        "coverage_complete": 0,
        "verified": 0,
    }
    failure_counts: dict[str, int] = {}

    def evaluate(chosen: list[Action]) -> None:
        stats["subsets_visited"] += 1
        if not _covers_all_violations(request.tree, violation_uids, chosen):
            return
        stats["coverage_complete"] += 1
        out = apply_actions(request, chosen)
        verification = verify_outbound(request, out, required_group)
        stats["verified"] += 1
        if not verification.ok:
            codes = []
            if verification.remaining_violations:
                codes.append("remaining_classification_violation")
            if verification.structural_errors:
                codes.append("structural_error")
            for name, rr in verification.readability.items():
                if not rr.readable:
                    codes.append(f"body_unreadable:{name}")
            for code in codes:
                failure_counts[code] = failure_counts.get(code, 0) + 1
            return
        plan = Plan(
            actions=tuple(chosen),
            cost=round(sum(a.cost for a in chosen), 9),
            verification=verification,
            outbound=out,
        )
        _build_decisions(request, analysis, plan, verification)
        feasible_plans.append(plan)

    # 组合枚举：每个子集恰好访问一次；按索引递增扩展，保证兼容剪枝正确。
    def dfs(start: int, chosen: list[Action]) -> None:
        evaluate(chosen)
        for i in range(start, len(actions)):
            candidate = actions[i]
            if _pairwise_compatible(request, chosen, candidate):
                stats["compatible_subsets"] += 1
                chosen.append(candidate)
                dfs(i + 1, chosen)
                chosen.pop()

    dfs(0, [])

    feasible_plans.sort(key=_plan_key)
    ranked = [p.to_summary() for p in feasible_plans]
    best = feasible_plans[0] if feasible_plans else None

    blocking: list[str] = []
    if best is None:
        blocking = list(catalog.problems)
        if not blocking:
            if not violation_uids:
                blocking.append(
                    "未发现违规但复核未通过（请检查客户端正文渲染配置与必需正文标记）。"
                )
            else:
                blocking.append(
                    f"共 {len(violation_uids)} 个违规部分，但不存在同时满足分级合规与"
                    f"全部客户端必需正文可读的动作组合。"
                )
        for code, count in sorted(failure_counts.items()):
            blocking.append(f"复核失败统计 {code}: {count} 个候选组合")

    stats["feasible_plans"] = len(feasible_plans)
    stats["elapsed_seconds"] = round(time.perf_counter() - started, 6)
    stats["failure_counts"] = failure_counts

    return DecisionResult(
        feasible=best is not None,
        analysis=analysis,
        catalog=catalog,
        optimal=best,
        ranked_plans=ranked,
        blocking_reasons=blocking,
        stats=stats,
        required_group_uid=required_group,
    )
