"""Human-readable report rendering for CLI / demo output."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from .model import (
    DECISION_BASELINE,
    DECISION_DUPLICATE_BODY,
    DECISION_NOT_YET_RECEIVED,
    DECISION_SAME_SEQ_CONFLICT,
    DECISION_STALE_SEQ,
    DayView,
    DecisionEvent,
    IdentityTrace,
    SealSnapshot,
    SessionView,
    Status,
)
from .timezones import utc_iso

DECISION_CN = {
    DECISION_BASELINE: "基线",
    "winner": "生效",
    DECISION_DUPLICATE_BODY: "重复同文",
    DECISION_STALE_SEQ: "旧序号被压制",
    DECISION_SAME_SEQ_CONFLICT: "同序号异文-歧义",
    DECISION_NOT_YET_RECEIVED: "当时尚未收到",
    "no_visible_version": "无可见版本",
    "pending": "待裁决",
}

KIND_CN = {"invite": "主邀请", "reschedule": "改期", "cancel": "撤回"}


def _wall(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "—"


def _slot_line(display, end_display=None, prefix: str = "") -> str:
    if display is None:
        return f"{prefix}无确定显示时间"
    end = f"–{_wall(end_display.wall)[11:]}" if end_display else ""
    abbr = f" {display.abbr}" if display.abbr else ""
    return (
        f"{prefix}{_wall(display.wall)}{end} "
        f"[{display.zone}{abbr} {display.offset_text()}]"
    )


def _render_trace(trace: IdentityTrace, indent: str = "    ") -> list[str]:
    lines: list[str] = []
    head_status = trace.status.label_cn if trace.status else "不可见"
    lines.append(
        f"{indent}身份 {trace.identity_key}  → 裁决：{trace.resolution} / {head_status}"
    )
    if trace.effective_mail_id:
        lines.append(
            f"{indent}生效原邮件编号：{trace.effective_mail_id}"
            + (f"（同文合并：{', '.join(trace.effective_mail_ids)}）"
               if len(trace.effective_mail_ids) > 1 else "")
        )
    lines.append(f"{indent}说明：{trace.explanation}")
    lines.append(f"{indent}邮件流水（按实际收到时间）：")
    for ev in trace.events:
        flag = DECISION_CN.get(ev.decision, ev.decision)
        recv = utc_iso(ev.received_at)
        lines.append(
            f"{indent}  - {ev.mail_id} <{KIND_CN.get(ev.kind, ev.kind)}> "
            f"seq={ev.seq} 收到 {recv}  [{flag}]"
        )
        if ev.detail:
            lines.append(f"{indent}      {ev.detail}")
    return lines


def _render_session(session: SessionView) -> list[str]:
    lines: list[str] = []
    tag = f"[{session.status.label_cn}]"
    title = f" {session.title}" if session.title else ""
    lines.append(
        f"  {tag} {_slot_line(session.display, session.end_display)}"
        f"{title} · {session.series_id} 第{session.occurrence_index + 1}场"
    )
    lines.append(
        f"      原定本地时刻（身份）：{session.original_wall.isoformat()} "
        f"{session.original_zone}"
    )
    if session.status == Status.UNDETERMINED:
        lines.append(f"      涉及原邮件编号（同序号异文，保留歧义）：{', '.join(session.mail_ids)}")
        lines.append("      候选场次：")
        for cand in session.candidates:
            lines.append(
                f"        · [{cand.status.label_cn}] {_slot_line(cand.display, cand.end_display)}"
                f"  原邮件 {cand.mail_id}（指纹 {cand.fingerprint}）"
            )
    else:
        lines.append(f"      原邮件编号：{session.mail_id}")
        if session.status == Status.CANCELED:
            lines.append("      该场已被序号更高的撤回取消，日历按取消状态显示原槽位。")
        elif len(session.candidates) == 1 and session.candidates[0].source_wall != session.original_wall:
            cand = session.candidates[0]
            lines.append(
                f"      单次改期引用原定时刻 {session.original_wall.isoformat()}，"
                f"已挪至 {cand.source_wall.isoformat()} {cand.source_zone}，身份不变。"
            )
    lines.append(f"      裁决依据：{session.trace.explanation}")
    return lines


def render_day_view(view: DayView, show_traces: bool = True,
                    show_why_block: bool = True) -> str:
    out: list[str] = []
    out.append("=" * 78)
    out.append(
        f"指定日期 {view.query_date.isoformat()}｜显示时区 {view.display_tz}｜"
        f"回放时点(as-of) {utc_iso(view.as_of)}"
    )
    out.append("=" * 78)

    out.append(f"\n一、当日日历可显示的具体场次（{len(view.sessions)} 场）")
    if not view.sessions:
        out.append("  （当日没有任何生效场次）")
    for session in view.sessions:
        out.extend(_render_session(session))
        out.append("")

    if view.reviews:
        out.append(f"二、关联身份裁决（{len(view.reviews)} 个：引用当日原定槽位或已挪走）")
        for review in view.reviews:
            out.append(
                f"  ◆ {review.series_id} 第{review.trace.occurrence_index + 1}场 "
                f"原定 {review.original_wall.isoformat()} {review.original_zone}"
            )
            if review.display_dates:
                out.append(
                    f"    当前生效槽位的显示日期：{', '.join(d.isoformat() for d in review.display_dates)}"
                    f"（查询日 {view.query_date.isoformat()} 当日不直接显示该行）"
                )
            out.extend(_render_trace(review.trace))
            out.append("")

    if show_traces and not view.reviews:
        # Traces for sessions are already printed inline; nothing extra.
        pass

    if show_why_block:
        stale_events = _collect_stale_update_events(view)
        if stale_events:
            out.append("三、为什么“后来收到的旧撤回/旧更新”没有改变当日视图")
            for trace, ev in stale_events:
                out.append(
                    f"  · 旧邮件 {ev.mail_id}（{KIND_CN.get(ev.kind, ev.kind)}，"
                    f"序号 {ev.seq}，实际收到 {utc_iso(ev.received_at)}）"
                    f" → 身份 {trace.identity_key}"
                )
                out.append(f"    {ev.detail}")
                winner = next(
                    (e for e in trace.events
                     if e.decision == "winner" and e.mail_id != ev.mail_id),
                    None,
                )
                if winner is None:
                    winner = next(
                        (e for e in trace.events
                         if e.decision == DECISION_BASELINE and e.mail_id != ev.mail_id),
                        None,
                    )
                if winner is not None:
                    out.append(
                        f"    当日有效版本来自 {winner.mail_id}（序号 {winner.seq}，"
                        f"收到 {utc_iso(winner.received_at)}）；可见性门槛"
                        "（实际收到时间 ≤ 打开邮件时点）该旧邮件虽已通过，"
                        "但序号门槛失败：序号较旧的更新不得覆盖较新版本。"
                    )
                out.append(
                    "    因此当日日历保持较新版本所规定的场次（改期/正常/取消/未定），"
                    "旧邮件只作为被压制的审计记录保留；可运行 "
                    "`python3 -m replay_invites why --mail "
                    f"{ev.mail_id}` 查看完整裁决。"
                )
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _collect_stale_update_events(
    view: DayView,
) -> list[tuple[IdentityTrace, DecisionEvent]]:
    """Collect suppressed *update* mails on identities connected to the date."""
    relevant_traces: list[IdentityTrace] = [s.trace for s in view.sessions]
    relevant_traces.extend(r.trace for r in view.reviews)
    found: list[tuple[IdentityTrace, DecisionEvent]] = []
    seen: set[tuple[str, str]] = set()
    for trace in relevant_traces:
        for ev in trace.events:
            if ev.decision == DECISION_STALE_SEQ and ev.role == "update":
                key = (trace.identity_key, ev.mail_id)
                if key not in seen:
                    seen.add(key)
                    found.append((trace, ev))
    return found


def render_trace_report(traces: Iterable[IdentityTrace]) -> str:
    out: list[str] = []
    for trace in traces:
        out.extend(_render_trace(trace))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_seal_timeline(snapshots: list[SealSnapshot]) -> str:
    out: list[str] = []
    out.append("=" * 78)
    out.append("按封存时点回放：各封存点重建出的身份版本")
    out.append("=" * 78)
    for snap in snapshots:
        out.append("")
        out.append(f"● 封存点 {snap.seal_id} @ {utc_iso(snap.sealed_at)}  {snap.note}")
        for row in snap.summary_rows():
            status = row["status"] or "不可见"
            decisions = " ".join(
                f"{mail}={DECISION_CN.get(dec, dec)}"
                for mail, dec in row["decisions"].items()
            )
            out.append(
                f"  - {row['identity']}  [{row['resolution']}/{status}] "
                f"生效={row['effective_mail_id'] or '—'}"
            )
            out.append(f"      {decisions}")
    return "\n".join(out).rstrip() + "\n"


def render_mail_explanation(traces: list[IdentityTrace], mail_id: str) -> str:
    out = [f"邮件 {mail_id} 的版本裁决明细：", "=" * 78]
    for trace in traces:
        if any(e.mail_id == mail_id for e in trace.events):
            out.extend(_render_trace(trace))
            out.append("")
    return "\n".join(out).rstrip() + "\n"
