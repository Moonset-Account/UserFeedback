"""策略路径核验核心。

每条候选链从信任根的策略集合**独立**展开：根策略集合中的每个策略对应一条
“根策略 → 当前策略”的轨道（track），轨道沿途记录每一层的衔接方式。
三种额度随轨道共享、逐层收紧；普通下级层消耗一层，自命名密钥接替层不消耗。

定义的衔接语义（确定性、可测试）：

1. 显式衔接优先：当前策略被下一张证书直接列明，或经该证书声明且额度允许的
   跨机构映射 ``(当前策略 -> 证书列明策略)`` 转换；
2. 无显式衔接时，通配策略 anyPolicy 在额度允许下兜底，且**不改变当前策略**
   （anyPolicy 层不应用映射，映射只在显式衔接时生效）；
3. 两者都不可得时按原因分类终止：映射被抑制 > 通配被抑制 > 明确不匹配。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .chains import DEFAULT_MAX_DEPTH, enumerate_chains
from .model import (
    ANY_POLICY,
    Budgets,
    Cert,
    PolicyMatch,
    PolicyStep,
    QualificationResult,
    Reason,
    Status,
    TrustAnchor,
    VerificationReport,
    dedupe_keep_order,
)

#: 失败原因的优先级：映射被抑制优先于通配抑制，二者优先于明确无资格，
#: 缺中间凭证只在不存在完整候选链时整体生效。
_REASON_ORDER = {
    Reason.MAPPING_SUPPRESSED: 0,
    Reason.ANY_POLICY_INHIBITED: 1,
    Reason.EXPLICIT_POLICY_REQUIRED: 2,
    Reason.POLICY_MISMATCH: 3,
    Reason.LEAF_MISMATCH: 4,
}


@dataclass
class _Track:
    """一条“根策略 → 当前策略”的存活轨道。"""

    root_policy: str
    current: str
    history: List[PolicyMatch] = field(default_factory=list)
    death: Optional[Reason] = None
    last_match_explicit: bool = False

    @property
    def alive(self) -> bool:
        return self.death is None


@dataclass(frozen=True)
class ChainExpansion:
    """单条候选链的展开结果。"""

    chain: Tuple[str, ...]
    steps: Tuple[PolicyStep, ...]
    terminal: Dict[str, str]
    histories: Dict[str, List[PolicyMatch]]
    dead_reasons: Tuple[Reason, ...]


def _project_history(
    root_policy: str,
    steps: Sequence[PolicyStep],
) -> Tuple[PolicyStep, ...]:
    """把全链步骤裁剪为只保留与指定根策略相关的衔接。"""
    projected: List[PolicyStep] = []
    for step in steps:
        matches = tuple(m for m in step.matches if m.root_policy == root_policy)
        if not matches:
            continue
        projected.append(
            PolicyStep(
                layer=step.layer,
                cert_id=step.cert_id,
                subject=step.subject,
                issuer=step.issuer,
                self_issued=step.self_issued,
                budgets_before=step.budgets_before,
                budgets_after=step.budgets_after,
                matches=matches,
                suppressed_mappings=step.suppressed_mappings,
                wildcard_inhibited=step.wildcard_inhibited,
                explicit_policy_satisfied=step.explicit_policy_satisfied,
            )
        )
    return tuple(projected)


def expand_chain(
    anchor: TrustAnchor,
    chain: Sequence[Cert],
    initial_budgets: Budgets,
) -> ChainExpansion:
    """对一条根到叶的候选链独立展开策略状态。

    :param anchor: 信任根（提供根策略集合，根本身不消耗额度）。
    :param chain: 根到叶顺序的证书序列，全部为非根证书。
    :param initial_budgets: 该链独立初始化的三种额度。
    """
    tracks: List[_Track] = [
        _Track(root_policy=p, current=p) for p in sorted(anchor.policies)
    ]
    budgets = initial_budgets
    steps: List[PolicyStep] = []
    dead_reasons: List[Reason] = []
    histories_snapshot: Dict[str, List[PolicyMatch]] = {}

    for layer, cert in enumerate(chain, start=1):
        budgets_before = budgets
        # 1) 证书自带约束只能收紧（min），永远不能重置/放松。
        budgets = budgets.tighten(cert.constraints)

        policies = set(cert.policies)
        explicit_policies = {p for p in policies if p != ANY_POLICY}
        mapping_allowed = budgets.policy_mapping > 0
        wildcard_allowed = budgets.any_policy > 0
        wildcard_inhibited = ANY_POLICY in policies and not wildcard_allowed

        # 该证书声明、但因映射额度为 0 而被抑制的映射（仅记录与存活轨道
        # 相关、且目标策略确实被本证书列明者）。
        suppressed_mappings: List[Tuple[str, str]] = []
        if not mapping_allowed:
            alive_currents = {t.current for t in tracks if t.alive}
            for src, dst in cert.mappings:
                if src in alive_currents and dst in explicit_policies:
                    suppressed_mappings.append((src, dst))

        next_tracks: List[_Track] = []
        layer_matches: List[PolicyMatch] = []
        layer_explicit_hits = 0

        for track in tracks:
            if not track.alive:
                next_tracks.append(track)
                continue

            # 2a) 显式衔接：直接相等优先，其次额度允许的跨机构映射。
            explicit_target: Optional[str] = None
            via_mapping: Optional[Tuple[str, str]] = None
            if track.current in explicit_policies:
                explicit_target = track.current
            elif mapping_allowed:
                for src, dst in cert.mappings:
                    if src == track.current and dst in explicit_policies:
                        explicit_target = dst
                        via_mapping = (src, dst)
                        break

            used_wildcard = False
            if explicit_target is not None:
                matched = explicit_target
                track.last_match_explicit = True
                layer_explicit_hits += 1
            elif ANY_POLICY in policies and wildcard_allowed:
                # 2b) 通配兜底：保留当前策略，不应用映射。
                matched = track.current
                used_wildcard = True
                track.last_match_explicit = False
            else:
                # 2c) 无路可走：按原因分类终止该轨道。
                wanted_mapping = any(
                    src == track.current and dst in explicit_policies
                    for src, dst in cert.mappings
                )
                if wanted_mapping and not mapping_allowed:
                    track.death = Reason.MAPPING_SUPPRESSED
                elif ANY_POLICY in policies:
                    track.death = Reason.ANY_POLICY_INHIBITED
                else:
                    track.death = Reason.POLICY_MISMATCH
                dead_reasons.append(track.death)
                histories_snapshot[track.root_policy] = list(track.history)
                next_tracks.append(track)
                continue

            match = PolicyMatch(
                root_policy=track.root_policy,
                previous_policy=track.current,
                matched_policy=matched,
                via_mapping=via_mapping,
                used_wildcard=used_wildcard,
            )
            track.history.append(match)
            track.current = matched
            layer_matches.append(match)
            next_tracks.append(track)

        tracks = next_tracks

        # 3) 显式策略宽限按轨道判断：宽限为 0 时，本层仅通配衔接的
        #    存活轨道必须终止（显式衔接的轨道不受影响）。
        if budgets.explicit_grace == 0:
            for track in tracks:
                if track.alive and not track.last_match_explicit:
                    track.death = Reason.EXPLICIT_POLICY_REQUIRED
                    dead_reasons.append(track.death)
                    histories_snapshot[track.root_policy] = list(track.history)

        # 4) 普通下级层消耗一层；自命名密钥接替层只继承收紧后的额度。
        if not cert.is_self_issued:
            budgets = budgets.consume_layer()

        steps.append(
            PolicyStep(
                layer=layer,
                cert_id=cert.cert_id,
                subject=cert.subject,
                issuer=cert.issuer,
                self_issued=cert.is_self_issued,
                budgets_before=budgets_before,
                budgets_after=budgets,
                matches=tuple(layer_matches),
                suppressed_mappings=tuple(sorted(set(suppressed_mappings))),
                wildcard_inhibited=wildcard_inhibited,
                explicit_policy_satisfied=layer_explicit_hits > 0,
            )
        )

    terminal: Dict[str, str] = {}
    histories: Dict[str, List[PolicyMatch]] = {}
    for track in tracks:
        if track.alive:
            terminal[track.root_policy] = track.current
            histories[track.root_policy] = list(track.history)
    histories.update(histories_snapshot)

    unique_reasons = sorted(set(dead_reasons), key=lambda r: _REASON_ORDER[r])
    return ChainExpansion(
        chain=tuple(c.cert_id for c in chain),
        steps=tuple(steps),
        terminal=terminal,
        histories=histories,
        dead_reasons=tuple(unique_reasons),
    )


def verify(
    certs: Sequence[Cert],
    anchor: TrustAnchor,
    leaf: str,
    required_policies: Sequence[str],
    initial_budgets: Budgets,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> VerificationReport:
    """策略路径核验入口。

    :param certs: 按签发关系连接、且签名已核对通过的证书集合。
    :param anchor: 指定信任根及其根端策略集合。
    :param leaf: 目标实体（``cert_id`` 或机构名称）。
    :param required_policies: 客户端要求的根端资格（根策略标识），至少一项。
    :param initial_budgets: 三种非负深度额度，每条候选链独立初始化为同一值。
    :param max_depth: 候选链最大证书数。
    :returns: :class:`VerificationReport`，每项被认可资格给出一条完整策略链，
        并区分缺中间凭证、映射被抑制与明确无资格。
    """
    if not isinstance(anchor, TrustAnchor):
        raise TypeError("anchor 必须是 TrustAnchor")
    if not isinstance(initial_budgets, Budgets):
        raise TypeError("initial_budgets 必须是 Budgets")
    required = dedupe_keep_order(list(required_policies))
    if not required:
        raise ValueError("required_policies 至少包含一项客户端要求的资格")
    for req in required:
        if not isinstance(req, str) or not req:
            raise TypeError("required_policies 中的策略标识必须是非空字符串")
        if req == ANY_POLICY:
            raise ValueError("客户端要求的资格必须是具体根策略，不能是通配策略")
    certs = list(certs)
    by_id = {c.cert_id: c for c in certs}
    if len(by_id) != len(certs):
        raise ValueError("cert_id 在证书集合中必须唯一")

    chains, missing_links = enumerate_chains(
        certs, anchor, leaf, max_depth=max_depth
    )

    expansions: List[ChainExpansion] = [
        expand_chain(anchor, [by_id[cid] for cid in chain], initial_budgets)
        for chain in chains
    ]

    qualified: List[QualificationResult] = []
    chain_failures: List[Tuple[Tuple[str, ...], Tuple[Reason, ...]]] = []

    for req in required:
        best: Optional[Tuple[ChainExpansion, str]] = None
        for expansion in expansions:
            leaf_policy = expansion.terminal.get(req)
            if leaf_policy is not None:
                # 轨道由该根策略独立展开且在终点仍存活，即满足
                # “终点匹配客户端要求的根端资格”的对应要求。
                if best is None or len(expansion.chain) < len(best[0].chain):
                    best = (expansion, leaf_policy)
        if best is None:
            continue
        expansion, leaf_policy = best
        projected = _project_history(req, expansion.steps)
        satisfied_in_chain = all(r in expansion.terminal for r in required)
        qualified.append(
            QualificationResult(
                required_policy=req,
                chain=expansion.chain,
                leaf_policy=leaf_policy,
                steps=projected,
                all_required_satisfied_in_this_chain=satisfied_in_chain,
            )
        )

    # 凡有轨道中途终止的候选链都登记原因——即使同一条链同时认可了
    # 其他资格（“半条链”情形），另一半的明确无资格仍然可查。
    for expansion in expansions:
        if expansion.dead_reasons:
            chain_failures.append((expansion.chain, expansion.dead_reasons))

    if qualified:
        status = Status.QUALIFIED
        reason = None
    elif not expansions:
        # 不存在完整候选链：问题在于缺少中间凭证，而非策略无资格。
        status = Status.MISSING_INTERMEDIATE
        reason = Reason.MISSING_INTERMEDIATE
    else:
        status = Status.NOT_QUALIFIED
        all_reasons = sorted(
            {r for _, reasons in chain_failures for r in reasons},
            key=lambda r: _REASON_ORDER[r],
        )
        reason = all_reasons[0] if all_reasons else Reason.POLICY_MISMATCH

    return VerificationReport(
        status=status,
        qualified=tuple(qualified),
        required_policies=required,
        candidate_chains=chains,
        missing_links=missing_links,
        chain_failures=tuple(chain_failures),
        reason=reason,
    )
