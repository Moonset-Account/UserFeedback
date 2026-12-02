"""Replay engine: rebuild the calendar version visible at an instant.

Pipeline for one occurrence identity (the main invitation's generated slot,
keyed by its *original local moment*):

1. **Generation** — the main invitation expands into ``count`` slots at fixed
   ``interval_days`` day steps from its local start wall time.  Wall times are
   kept naive (a fixed daily cadence keeps the same clock time); each slot's
   absolute instant is resolved through the zone offset table, applying the
   early/late flag inside DST overlaps.
2. **Visibility gate** — only mail actually received by the as-of instant is
   in the candidate set (receipt time, never archive/order of ingestion, is
   the visibility key).
3. **Sequence adjudication** — among visible bodies, the highest sequence
   number wins.  A lower-sequence update — even if received *later* — is
   recorded as ``stale_lower_sequence`` and cannot overwrite.
4. **Tie handling** — if the highest sequence is shared by bodies with
   different fingerprints, the occurrence is ``undetermined`` and every
   candidate body / mail number is retained (ambiguity is not resolved away).
   Identical bodies from different mail ids are deduplicated as duplicates.

The same engine powers a single date view (``day_view``) and the archive
timeline (``seal_timeline``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

from .model import (
    DECISION_BASELINE,
    DECISION_DUPLICATE_BODY,
    DECISION_NOT_YET_RECEIVED,
    DECISION_SAME_SEQ_CONFLICT,
    DECISION_STALE_SEQ,
    DECISION_WINNER,
    Dataset,
    DayView,
    DecisionEvent,
    IdentityReview,
    IdentityTrace,
    MailMessage,
    Outcome,
    SealSnapshot,
    SeriesSpec,
    SessionView,
    Status,
    body_fingerprint,
)
from .timezones import UTC, TimezoneRegistry, coerce_instant, utc_iso

KIND_CN_INNER = {"invite": "主邀请", "reschedule": "改期", "cancel": "撤回"}


@dataclass(frozen=True)
class Occurrence:
    """One generated session of a main invitation."""

    series: SeriesSpec
    index: int
    original_wall: datetime          # naive wall in series.tz
    start_utc: datetime              # resolved absolute start
    end_utc: datetime
    pass_label: str                  # unique | early | late for the start

    @property
    def identity_key(self) -> str:
        return f"{self.series.series_id}|{self.series.tz}|{self.original_wall.isoformat()}"


@dataclass
class ReplayState:
    """All identity traces reconstructed at one as-of instant."""

    as_of: datetime
    traces: list[IdentityTrace]

    def trace(self, identity_key: str) -> Optional[IdentityTrace]:
        for tr in self.traces:
            if tr.identity_key == identity_key:
                return tr
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class ReplayEngine:
    def __init__(self, registry: TimezoneRegistry):
        self.zones = registry

    @classmethod
    def from_dataset(cls, dataset: Dataset) -> "ReplayEngine":
        return cls(dataset.registry)

    # ------------------------------------------------------------------ #
    # Occurrence generation
    # ------------------------------------------------------------------ #
    def occurrences(self, series: SeriesSpec) -> list[Occurrence]:
        """Expand a main invitation into its fixed-cadence occurrences."""
        result: list[Occurrence] = []
        policy = series.overlap_policy  # may be None -> zone default
        for index in range(series.count):
            wall = series.start_local + timedelta(days=index * series.interval_days)
            resolved = self.zones.resolve(series.tz, wall, policy)  # type: ignore[arg-type]
            duration = timedelta(minutes=series.duration_minutes)
            result.append(
                Occurrence(
                    series=series,
                    index=index,
                    original_wall=wall,
                    start_utc=resolved.utc,
                    end_utc=resolved.utc + duration,
                    pass_label=resolved.pass_label,
                )
            )
        return result

    # ------------------------------------------------------------------ #
    # Matching
    # ------------------------------------------------------------------ #
    @staticmethod
    def message_targets(mail: MailMessage, occ: Occurrence) -> bool:
        target_zone = mail.tz or occ.series.tz
        return (
            mail.series_id == occ.series.series_id
            and mail.target_original_local == occ.original_wall
            and target_zone == occ.series.tz
        )

    def _resolve_slot(
        self, zone_name: str, wall: datetime, policy: Optional[str]
    ) -> tuple[datetime, str]:
        resolved = self.zones.resolve(zone_name, wall, policy)  # type: ignore[arg-type]
        return resolved.utc, resolved.pass_label

    # ------------------------------------------------------------------ #
    # Version adjudication for one identity
    # ------------------------------------------------------------------ #
    def resolve_identity(
        self,
        series: SeriesSpec,
        occ: Occurrence,
        messages: list[MailMessage],
        as_of: datetime,
    ) -> IdentityTrace:
        as_of = _as_utc(as_of)
        identity = occ.identity_key
        events: list[DecisionEvent] = []
        # Each visible candidate version is represented by a _Version-like dict.
        versions: list[dict] = []

        # ---- Baseline: the main invitation itself -------------------- #
        baseline_visible = _as_utc(series.received_at) <= as_of
        baseline_fp = body_fingerprint({
            "kind": "invite",
            "series_id": series.series_id,
            "index": occ.index,
            "tz": series.tz,
            "start": occ.original_wall.isoformat(),
            "duration_minutes": series.duration_minutes,
        })
        if baseline_visible:
            events.append(DecisionEvent(
                mail_id=series.mail_id, role="series_invite", kind="invite",
                seq=series.seq, received_at=_as_utc(series.received_at),
                visible=True, decision=DECISION_BASELINE,
                detail=(
                    f"主邀请 {series.mail_id}（序号 {series.seq}）于 "
                    f"{utc_iso(_as_utc(series.received_at))} 实际收到，"
                    f"生成第 {occ.index + 1} 场（原定本地时刻 "
                    f"{occ.original_wall.isoformat()} {series.tz}），作为基线版本。"
                ),
            ))
            versions.append({
                "mail_id": series.mail_id,
                "mail_ids": [series.mail_id],
                "seq": series.seq,
                "fingerprint": baseline_fp,
                "status": Status.SCHEDULED,
                "slot_utc": occ.start_utc,
                "end_utc": occ.end_utc,
                "source_zone": series.tz,
                "source_wall": occ.original_wall,
                "kind": "invite",
                "received_at": _as_utc(series.received_at),
                "event": events[-1],
            })
        else:
            events.append(DecisionEvent(
                mail_id=series.mail_id, role="series_invite", kind="invite",
                seq=series.seq, received_at=_as_utc(series.received_at),
                visible=False, decision=DECISION_NOT_YET_RECEIVED,
                detail=(
                    f"主邀请 {series.mail_id} 直到 {utc_iso(_as_utc(series.received_at))} "
                    f"才实际收到，晚于回放时点 {utc_iso(as_of)}，该系列当时尚不可见。"
                ),
            ))

        # ---- Single-instance mails referencing this identity ---------- #
        targeting = [m for m in messages if self.message_targets(m, occ)]
        targeting.sort(key=lambda m: (_as_utc(m.received_at), m.mail_id))
        for mail in targeting:
            received = _as_utc(mail.received_at)
            visible = received <= as_of
            if not visible:
                events.append(DecisionEvent(
                    mail_id=mail.mail_id, role="update", kind=mail.kind,
                    seq=mail.seq, received_at=received, visible=False,
                    decision=DECISION_NOT_YET_RECEIVED,
                    detail=(
                        f"邮件 {mail.mail_id}（{('改期' if mail.kind == 'reschedule' else '撤回')}，"
                        f"序号 {mail.seq}）于 {utc_iso(received)} 才收到，"
                        f"晚于回放时点 {utc_iso(as_of)}，不参与当时版本重建。"
                    ),
                ))
                continue

            target_zone = mail.tz or series.tz
            policy = series.overlap_policy if target_zone == series.tz else None
            if mail.kind == "cancel":
                slot_utc, pass_label = self._resolve_slot(
                    target_zone, mail.target_original_local, policy
                )
                duration = series.duration_minutes
                end_utc = slot_utc + timedelta(minutes=duration)
                payload = {
                    "kind": "cancel",
                    "target_tz": target_zone,
                    "target": mail.target_original_local.isoformat(),
                }
                status = Status.CANCELED
                source_wall = mail.target_original_local
                source_zone = target_zone
                slot_for_fp = mail.target_original_local.isoformat()
            else:
                dest_zone = mail.new_tz or series.tz
                assert mail.new_local is not None
                slot_utc, pass_label = self._resolve_slot(
                    dest_zone, mail.new_local,
                    series.overlap_policy if dest_zone == series.tz else None,
                )
                duration = mail.duration_minutes or series.duration_minutes
                end_utc = slot_utc + timedelta(minutes=duration)
                payload = {
                    "kind": "reschedule",
                    "target_tz": target_zone,
                    "target": mail.target_original_local.isoformat(),
                    "new_tz": dest_zone,
                    "new": mail.new_local.isoformat(),
                    "duration_minutes": duration,
                }
                status = Status.SCHEDULED
                source_wall = mail.new_local
                source_zone = dest_zone
                slot_for_fp = mail.new_local.isoformat()

            fp = body_fingerprint(payload, body_text=mail.body_text)
            event = DecisionEvent(
                mail_id=mail.mail_id, role="update", kind=mail.kind,
                seq=mail.seq, received_at=received, visible=True,
                decision="pending",
                detail=(
                    f"邮件 {mail.mail_id}（{('改期' if mail.kind == 'reschedule' else '撤回')}，"
                    f"序号 {mail.seq}）实际收到于 {utc_iso(received)}；"
                    f"引用原定本地时刻 {mail.target_original_local.isoformat()} {target_zone}"
                    + (f"，新时间 {slot_for_fp} {source_zone}"
                       if mail.kind == "reschedule" else "（取消该场）")
                    + (f"；重叠时段按 {pass_label} 段解析" if pass_label != "unique" else "")
                    + "。"
                ),
            )
            events.append(event)
            versions.append({
                "mail_id": mail.mail_id,
                "mail_ids": [mail.mail_id],
                "seq": mail.seq,
                "fingerprint": fp,
                "status": status,
                "slot_utc": slot_utc,
                "end_utc": end_utc,
                "source_zone": source_zone,
                "source_wall": source_wall,
                "kind": mail.kind,
                "received_at": received,
                "duration_minutes": duration,
                "event": event,
            })

        has_targeting_mail = bool(targeting)

        # ---- Adjudication -------------------------------------------- #
        if not versions:
            explanation = (
                f"身份 {identity} 在 {utc_iso(as_of)} 时尚无任何已收到的主邀请或更新，"
                "当日日历不显示该场次。"
            )
            for ev in events:
                if ev.decision == "pending":
                    ev.decision = DECISION_NOT_YET_RECEIVED
            return IdentityTrace(
                identity_key=identity, series_id=series.series_id,
                title=series.title, occurrence_index=occ.index,
                original_zone=series.tz, original_wall=occ.original_wall,
                as_of=as_of, resolution="not_visible", status=None,
                effective_mail_id=None, effective_mail_ids=[],
                outcomes=[], events=events, explanation=explanation,
                has_targeting_mail=has_targeting_mail,
            )

        max_seq = max(v["seq"] for v in versions)
        top = [v for v in versions if v["seq"] == max_seq]
        lower = [v for v in versions if v["seq"] < max_seq]

        # Group the top-sequence versions by body fingerprint.
        groups: dict[str, list[dict]] = {}
        for v in top:
            groups.setdefault(v["fingerprint"], []).append(v)

        outcomes: list[Outcome] = []
        effective_mail_id: Optional[str] = None
        effective_mail_ids: list[str] = []
        resolution: str
        status: Status
        explanation_parts: list[str] = []

        # Mark lower-sequence events as stale (the key rule).
        for v in lower:
            v["event"].decision = DECISION_STALE_SEQ
            winner_ref = top[0]
            what = "主邀请基线" if v["kind"] == "invite" else "更新邮件"
            late_note = (
                "该邮件虽在有效版本之后才实际收到，"
                if _as_utc(v["received_at"]) > _as_utc(winner_ref["received_at"])
                else ""
            )
            v["event"].detail += (
                f" 裁决：{what} {v['mail_id']} 的序号 {v['seq']} 较当前最高序号 "
                f"{max_seq}（邮件 {winner_ref['mail_id']}）更旧；{late_note}"
                "按“序号较旧的更新不覆盖较新版本”规则记为被压制。"
            )

        if len(groups) == 1:
            fp, group_versions = next(iter(groups.items()))
            # Duplicate identical bodies: keep the earliest receipt as primary,
            # retain every mail id.
            group_versions.sort(key=lambda v: (v["received_at"], v["mail_id"]))
            primary = group_versions[0]
            mail_ids = [v["mail_id"] for v in group_versions]
            for v in group_versions:
                if v is primary:
                    v["event"].decision = DECISION_WINNER
                else:
                    v["event"].decision = DECISION_DUPLICATE_BODY
                    v["event"].detail += (
                        f" 裁决：与 {primary['mail_id']} 序号相同且正文版本一致，"
                        "视为重复投递，合并为同一版本。"
                    )
            for v in lower:
                pass
            outcome = Outcome(
                status=primary["status"], mail_id=primary["mail_id"],
                mail_ids=mail_ids, fingerprint=fp,
                slot_utc=primary["slot_utc"], end_utc=primary["end_utc"],
                source_zone=primary["source_zone"], source_wall=primary["source_wall"],
                seq=max_seq, duration_minutes=primary.get("duration_minutes",
                                                         series.duration_minutes),
            )
            outcomes.append(outcome)
            status = primary["status"]
            resolution = "effective"
            effective_mail_id = primary["mail_id"]
            effective_mail_ids = mail_ids

            kind_cn = {"invite": "主邀请时间", "reschedule": "改期后的新时间",
                       "cancel": "取消（按原定槽位）"}[primary["kind"]]
            explanation_parts.append(
                f"最高序号 {max_seq} 仅对应一种正文版本，由邮件 "
                f"{primary['mail_id']} 决定：状态={status.label_cn}，"
                f"显示槽位（事件时区 {primary['source_zone']}）"
                f"{primary['source_wall'].isoformat()}；版本类型={kind_cn}。"
            )
            stale_versions = [v for v in lower
                             if v["event"].decision == DECISION_STALE_SEQ]
            stale_baseline = [v for v in stale_versions if v["kind"] == "invite"]
            stale_updates = [v for v in stale_versions if v["kind"] != "invite"]
            if stale_baseline:
                desc = "、".join(
                    f"{v['mail_id']}（序号 {v['seq']}）" for v in stale_baseline
                )
                explanation_parts.append(
                    f"主邀请基线 {desc} 序号更低，已被序号 {max_seq} 的版本取代。"
                )
            if stale_updates:
                stale_desc = "；".join(
                    f"{v['mail_id']}（{KIND_CN_INNER.get(v['kind'], v['kind'])}，"
                    f"序号 {v['seq']}，实际收到 {utc_iso(v['received_at'])}）"
                    for v in stale_updates
                )
                winner_recv = utc_iso(primary["received_at"])
                late_after_winner = any(
                    _as_utc(v["received_at"]) > _as_utc(primary["received_at"])
                    for v in stale_updates
                )
                timing = (
                    "其中旧邮件的实际收到时间晚于当前有效版本，构成“后来收到的旧"
                    "更新”交错；" if late_after_winner else ""
                )
                explanation_parts.append(
                    f"另有序号更旧的更新 {stale_desc} 不覆盖该版本"
                    f"（当前有效邮件 {primary['mail_id']} 序号 {max_seq}、"
                    f"收到于 {winner_recv}）。{timing}"
                    "可见性门槛（收到时间≤回放时点）它已通过，但序号门槛失败："
                    "旧序号更新不得覆盖较新版本，因此该撤回/改期未改变当时视图。"
                )
        else:
            # Same sequence, different bodies -> preserve ambiguity.
            resolution = "ambiguous_same_seq"
            status = Status.UNDETERMINED
            all_conflict_ids: list[str] = []
            for fp, group_versions in groups.items():
                group_versions.sort(key=lambda v: (v["received_at"], v["mail_id"]))
                primary = group_versions[0]
                mail_ids = [v["mail_id"] for v in group_versions]
                all_conflict_ids.extend(mail_ids)
                for v in group_versions:
                    v["event"].decision = DECISION_SAME_SEQ_CONFLICT
                    v["event"].detail += (
                        f" 裁决：与同序号 {max_seq} 的其他邮件正文不同"
                        f"（指纹 {fp}），序号相同无法判定新旧，保留歧义，状态记为未定。"
                    )
                outcomes.append(Outcome(
                    status=primary["status"], mail_id=primary["mail_id"],
                    mail_ids=mail_ids, fingerprint=fp,
                    slot_utc=primary["slot_utc"], end_utc=primary["end_utc"],
                    source_zone=primary["source_zone"], source_wall=primary["source_wall"],
                    seq=max_seq,
                    duration_minutes=primary.get("duration_minutes", series.duration_minutes),
                ))
            effective_mail_ids = sorted(set(all_conflict_ids))
            conflict_desc = "、".join(effective_mail_ids)
            explanation_parts.append(
                f"序号同为 {max_seq} 的邮件 {conflict_desc} 正文互不相同，"
                "按规则不强行选择，该场次状态保留为“未定”，各候选时间与原邮件编号全部列出。"
            )
            stale_lower = [v for v in lower]
            if stale_lower:
                baseline_ids = [v["mail_id"] for v in stale_lower if v["kind"] == "invite"]
                update_ids = [f"{v['mail_id']}（序号{v['seq']}）"
                              for v in stale_lower if v["kind"] != "invite"]
                notes = []
                if baseline_ids:
                    notes.append("主邀请基线 " + "、".join(baseline_ids)
                                 + f" 序号更低（<{max_seq}），已被同序号冲突组越过")
                if update_ids:
                    notes.append("更低序号的更新 " + "、".join(update_ids)
                                 + " 同样不参与覆盖")
                if notes:
                    explanation_parts.append("；".join(notes) + "。")

        # Keep event order stable: baseline then messages sorted by receipt.
        explanation = " ".join(explanation_parts)
        return IdentityTrace(
            identity_key=identity, series_id=series.series_id,
            title=series.title, occurrence_index=occ.index,
            original_zone=series.tz, original_wall=occ.original_wall,
            as_of=as_of, resolution=resolution, status=status,
            effective_mail_id=effective_mail_id,
            effective_mail_ids=effective_mail_ids,
            outcomes=outcomes, events=events, explanation=explanation,
            has_targeting_mail=has_targeting_mail,
        )

    # ------------------------------------------------------------------ #
    # Whole-mailbox replay at an instant
    # ------------------------------------------------------------------ #
    def replay(self, dataset: Dataset, as_of: datetime) -> ReplayState:
        as_of = _as_utc(as_of)
        traces: list[IdentityTrace] = []
        for series in dataset.series:
            for occ in self.occurrences(series):
                traces.append(self.resolve_identity(series, occ, dataset.messages, as_of))
        return ReplayState(as_of=as_of, traces=traces)

    def traces_for_mail(
        self, dataset: Dataset, mail_id: str, as_of: Optional[datetime] = None
    ) -> list[IdentityTrace]:
        """Return identity traces whose adjudication references ``mail_id``."""
        mail = next((m for m in dataset.messages if m.mail_id == mail_id), None)
        if mail is None:
            # Maybe it is a series main invitation id.
            if any(s.mail_id == mail_id for s in dataset.series):
                return [tr for tr in self.replay(
                    dataset, as_of or self._default_as_of(dataset)
                ).traces if any(e.mail_id == mail_id for e in tr.events)]
            raise KeyError(f"unknown mail_id {mail_id!r}")
        target_series = next(s for s in dataset.series if s.series_id == mail.series_id)
        occ = next(
            (o for o in self.occurrences(target_series)
             if o.original_wall == mail.target_original_local
             and (mail.tz or target_series.tz) == target_series.tz),
            None,
        )
        if occ is None:
            raise KeyError(
                f"mail {mail_id} references original local moment "
                f"{mail.target_original_local} that no occurrence of "
                f"{mail.series_id} generates"
            )
        point = as_of or _as_utc(mail.received_at)
        return [self.resolve_identity(target_series, occ, dataset.messages, point)]

    @staticmethod
    def _default_as_of(dataset: Dataset) -> datetime:
        if dataset.seals:
            return max(s.sealed_at for s in dataset.seals)
        if dataset.messages:
            return max(m.received_at for m in dataset.messages)
        return datetime.now(UTC)

    # ------------------------------------------------------------------ #
    # Date view
    # ------------------------------------------------------------------ #
    def day_view(
        self,
        dataset: Dataset,
        query_date: date,
        as_of: Optional[datetime] = None,
        display_tz: Optional[str] = None,
        mailbox: Optional[str] = None,
    ) -> DayView:
        tz_name = display_tz or dataset.viewer_tz
        if not tz_name:
            raise ValueError("display_tz must be provided (or set Dataset.viewer_tz)")
        self.zones.get(tz_name)  # validate early

        if as_of is None:
            # Default "opening time" = end of the queried calendar day in the
            # display timezone (23:59:59 wall), i.e. every mail received that
            # day is visible.  Callers can pass an explicit opening instant.
            end_wall = datetime(query_date.year, query_date.month, query_date.day, 23, 59, 59)
            as_of = self.zones.resolve(tz_name, end_wall).utc
        as_of = _as_utc(coerce_instant(as_of, self.zones)) if not isinstance(as_of, datetime) else _as_utc(as_of)

        sessions: list[SessionView] = []
        reviews: list[IdentityReview] = []
        all_traces: list[IdentityTrace] = []

        for series in dataset.series:
            if mailbox is not None and series.mailbox != mailbox:
                continue
            for occ in self.occurrences(series):
                trace = self.resolve_identity(series, occ, dataset.messages, as_of)
                all_traces.append(trace)
                if trace.resolution == "not_visible":
                    continue
                candidates = trace.display_candidates(self.zones, tz_name)
                candidate_dates = sorted({c.display.date for c in candidates})
                original_display_wall, _ = self.zones.utc_to_wall(
                    tz_name, occ.start_utc
                )
                original_display_date = original_display_wall.date()

                if query_date in candidate_dates:
                    if trace.status == Status.UNDETERMINED:
                        earliest = min(candidates, key=lambda c: c.display.utc)
                        primary_display = earliest.display
                        primary_end = earliest.end_display
                        mail_id = None
                        mail_ids = trace.effective_mail_ids
                    else:
                        primary_display = candidates[0].display
                        primary_end = candidates[0].end_display
                        mail_id = trace.effective_mail_id
                        mail_ids = list(trace.effective_mail_ids)
                    sessions.append(SessionView(
                        identity_key=trace.identity_key,
                        series_id=trace.series_id,
                        title=trace.title,
                        occurrence_index=trace.occurrence_index,
                        original_zone=trace.original_zone,
                        original_wall=trace.original_wall,
                        query_date=query_date,
                        display_tz=tz_name,
                        status=trace.status or Status.UNDETERMINED,
                        mail_id=mail_id,
                        mail_ids=mail_ids,
                        display=primary_display,
                        end_display=primary_end,
                        candidates=candidates,
                        trace=trace,
                    ))
                elif original_display_date == query_date:
                    # The identity's original slot falls on the query date in the
                    # display zone, but its effective slot renders elsewhere
                    # (typically a cross-date reschedule).  Keep the
                    # adjudication review so the question "why did the late old
                    # withdrawal not change this day's view" is answerable.
                    reviews.append(IdentityReview(
                        identity_key=trace.identity_key,
                        series_id=trace.series_id,
                        title=trace.title,
                        original_wall=trace.original_wall,
                        original_zone=trace.original_zone,
                        appears_on_query_date=False,
                        display_dates=candidate_dates,
                        trace=trace,
                    ))

        sessions.sort(key=lambda s: (s.display.utc if s.display else datetime.max.replace(tzinfo=UTC),
                                     s.identity_key))
        reviews.sort(key=lambda r: (r.original_wall, r.identity_key))
        return DayView(
            query_date=query_date, display_tz=tz_name, as_of=as_of,
            sessions=sessions, reviews=reviews, traces=all_traces,
        )

    # ------------------------------------------------------------------ #
    # Archive / seal timeline
    # ------------------------------------------------------------------ #
    def seal_timeline(self, dataset: Dataset) -> list[SealSnapshot]:
        snapshots: list[SealSnapshot] = []
        for seal in sorted(dataset.seals, key=lambda s: s.sealed_at):
            state = self.replay(dataset, seal.sealed_at)
            snapshots.append(SealSnapshot(
                seal_id=seal.seal_id,
                sealed_at=_as_utc(seal.sealed_at),
                note=seal.note,
                traces=state.traces,
            ))
        return snapshots
