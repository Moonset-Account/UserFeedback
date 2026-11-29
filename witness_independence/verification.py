"""接管边界上的旧证据核验。

核心原则：**票据的独立性含义在签发时固定**。一张票是否与其他见证票
相互独立，永远按它签发时点生效的关系解析；临时接管结束后不会追溯
改变旧票的控制域。核验同时给出"当前视图"，若当前设备或控制域与
签发时不同，则标记该证据为 ``stale``（关系已漂移，旧结论仅在
签发时点的历史语义下成立）。
"""

from __future__ import annotations

from typing import Any, Optional, Sequence, Tuple

from .errors import UnresolvedTicketError
from .history import RelationshipHistory
from .models import EvidenceEvaluation, WitnessTicket


def evaluate_evidence(
    history: RelationshipHistory,
    ticket: WitnessTicket,
    as_of: Any,
    reference_tickets: Sequence[WitnessTicket] = (),
) -> EvidenceEvaluation:
    """核验一张已签发票据在接管边界前后的含义。

    :param history: 关系历史图。
    :param ticket: 待核验的旧票。
    :param as_of: 当前核验时刻（用于得到"当前视图"）。
    :param reference_tickets: 参照见证票；独立性按各票自身签发时点解析。
    :returns: :class:`EvidenceEvaluation`，含独立性、是否漂移与说明。

    解析失败（某时点缺少生效绑定）不会被吞掉，而是抛出
    :class:`~witness_independence.errors.UnresolvedTicketError`，
    由调用方决定如何处置缺口。
    """
    issuance_device, _issuance_admin, issuance_domain = history.resolve_ticket(ticket)

    try:
        current_device, _current_admin, current_domain = history.resolve_ticket(
            ticket, at=as_of
        )
        current_device_any: Optional[Any] = current_device
    except UnresolvedTicketError:
        # 当前时刻关系已不存在：当前视图为空，同样视为漂移。
        current_device_any = None
        current_domain = frozenset()

    notes: list[str] = []
    stale = False
    if current_device_any != issuance_device:
        stale = True
        notes.append(
            f"设备视图变化：签发时 {issuance_device!r}，当前 "
            f"{current_device_any!r}"
        )
    if current_domain != issuance_domain:
        stale = True
        added = tuple(sorted(current_domain - issuance_domain))
        removed = tuple(sorted(issuance_domain - current_domain))
        if added:
            notes.append(f"当前控制域新增节点 {added!r}（如接管生效）")
        if removed:
            notes.append(f"当前控制域移除节点 {removed!r}（如接管结束）")
    if not stale:
        notes.append("当前关系视图与签发时一致，证据未漂移")

    independent = True
    for ref in reference_tickets:
        if ref.ticket_id == ticket.ticket_id:
            continue
        ref_device, _ref_admin, ref_domain = history.resolve_ticket(ref)
        if ref_device == issuance_device:
            independent = False
            notes.append(
                f"与参照票 {ref.ticket_id!r} 在签发语义下共用设备 "
                f"{issuance_device!r}"
            )
        overlap = issuance_domain & ref_domain
        if overlap:
            independent = False
            notes.append(
                f"与参照票 {ref.ticket_id!r} 在签发语义下控制域相交于 "
                f"{sorted(overlap)!r}"
            )
    if independent:
        notes.append("按各票签发时点解析，该票与全部参照票相互独立")

    return EvidenceEvaluation(
        ticket_id=ticket.ticket_id,
        issued_at=ticket.issued_at,
        as_of=as_of,
        independent=independent,
        stale=stale,
        issuance_device=issuance_device,
        current_device=current_device_any,
        issuance_domain=issuance_domain,
        current_domain=current_domain,
        notes=tuple(notes),
    )


def pairwise_independence_report(
    history: RelationshipHistory,
    tickets: Sequence[WitnessTicket],
) -> Tuple[Tuple[Tuple[Any, Any], ...], Tuple[str, ...]]:
    """对一组票按各自签发时点做两两独立性检查。

    :returns: ``(冲突票号对, 说明列表)``；冲突票号对按票号排序。
    """
    conflicts: list[Tuple[Any, Any]] = []
    notes: list[str] = []
    resolved = {
        t.ticket_id: history.resolve_ticket(t) for t in tickets
    }
    ordered = sorted(tickets, key=lambda t: t.ticket_id)
    for i, first in enumerate(ordered):
        f_device, _f_admin, f_domain = resolved[first.ticket_id]
        for second in ordered[i + 1 :]:
            s_device, _s_admin, s_domain = resolved[second.ticket_id]
            pair_reasons: list[str] = []
            if f_device == s_device:
                pair_reasons.append(f"共用设备 {f_device!r}")
            overlap = f_domain & s_domain
            if overlap:
                pair_reasons.append(f"控制域相交于 {sorted(overlap)!r}")
            if pair_reasons:
                key = tuple(sorted((first.ticket_id, second.ticket_id)))
                conflicts.append(key)
                notes.append(
                    f"票 {key[0]!r} 与票 {key[1]!r}：" + "；".join(pair_reasons)
                )
    return tuple(conflicts), tuple(notes)
