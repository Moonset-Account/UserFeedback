"""Domain model for the invitation replay.

Input side
----------
* :class:`SeriesSpec` — one main invitation that generates ``count`` sessions
  at a fixed ``interval_days`` cadence from a local start wall time.  Its own
  email number / sequence / receipt time are the baseline version of every
  generated occurrence.
* :class:`MailMessage` — a later single-instance change (``reschedule``) or
  withdrawal (``cancel``).  It always references an occurrence by the
  occurrence's **original local moment** (``target_original_local``); even when
  a reschedule moves the session across dates, the identity stays the
  original one.
* :class:`SealPoint` — an archive/seal checkpoint used for timeline replays.

Output side
-----------
* :class:`TimeDisplay` — a slot rendered in a display timezone.
* :class:`CandidateView` — one resolved body of an occurrence.
* :class:`DecisionEvent` / :class:`IdentityTrace` — the auditable version
  adjudication for one occurrence identity at one as-of instant.
* :class:`SessionView` — one row of the requested date's calendar view.
* :class:`DayView` — the full answer for one date plus related identity
  reviews (including moved-away identities and suppressed old mail).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any, Optional

from .timezones import TimezoneRegistry


class Status(str, Enum):
    """Calendar state of a session."""

    SCHEDULED = "scheduled"        # 正常显示（含改期后的新时间）
    CANCELED = "canceled"          # 取消（撤回生效）
    UNDETERMINED = "undetermined"  # 未定：同序号、不同正文，保留歧义

    @property
    def label_cn(self) -> str:
        return {
            Status.SCHEDULED: "正常",
            Status.CANCELED: "取消",
            Status.UNDETERMINED: "未定",
        }[self]


# Stable machine-readable decision codes used in traces and tests.
DECISION_BASELINE = "baseline"
DECISION_WINNER = "winner"
DECISION_DUPLICATE_BODY = "duplicate_same_body"
DECISION_STALE_SEQ = "stale_lower_sequence"
DECISION_SAME_SEQ_CONFLICT = "same_sequence_body_conflict"
DECISION_NOT_YET_RECEIVED = "not_yet_received"
DECISION_NO_VISIBLE_VERSION = "no_visible_version"


def body_fingerprint(payload: dict[str, Any], body_text: Optional[str] = None) -> str:
    """Stable short fingerprint of an email body's version-defining content.

    If the raw body text is supplied it defines the identity of the body
    (two mails with identical structured fields but different prose are still
    different bodies — the problem's same-sequence/different-body rule).
    Otherwise the canonical structured payload is hashed.
    """
    if body_text is not None:
        blob = body_text
    else:
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass
class SeriesSpec:
    """A main recurring invitation."""

    series_id: str
    mail_id: str                       # 主邀请的原邮件编号
    start_local: datetime              # naive local wall time of occurrence #0
    tz: str                            # key into the timezone conversion tables
    received_at: datetime               # aware UTC actual receipt time
    interval_days: int = 1             # fixed day interval between sessions
    count: int = 1                     # number of generated occurrences
    duration_minutes: int = 60
    seq: int = 0                       # sequence number of the main invitation
    mailbox: str = "investigator@example.test"
    title: str = ""
    overlap_policy: Optional[str] = None  # override the zone's early/late flag


@dataclass
class MailMessage:
    """A single-instance reschedule or withdrawal email."""

    mail_id: str                       # 原邮件编号
    received_at: datetime              # aware UTC actual receipt time
    seq: int                           # sequence number carried by the mail
    kind: str                          # "reschedule" | "cancel"
    series_id: str
    target_original_local: datetime   # naive wall: the referenced original moment
    tz: Optional[str] = None           # zone of target_original_local (default series tz)
    new_local: Optional[datetime] = None   # reschedule destination wall time
    new_tz: Optional[str] = None           # destination zone (default series tz)
    duration_minutes: Optional[int] = None
    body_text: Optional[str] = None
    archived_at: Optional[datetime] = None
    note: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ("reschedule", "cancel"):
            raise ValueError(f"MailMessage.kind must be 'reschedule' or 'cancel', got {self.kind!r}")
        if self.kind == "reschedule" and self.new_local is None:
            raise ValueError(f"reschedule mail {self.mail_id} requires new_local")


@dataclass
class SealPoint:
    """An archive/seal checkpoint."""

    seal_id: str
    sealed_at: datetime                # aware UTC
    note: str = ""


@dataclass
class Dataset:
    """Everything needed to replay one mailbox's archived mail."""

    case_id: str
    registry: TimezoneRegistry
    series: list[SeriesSpec]
    messages: list[MailMessage]
    seals: list[SealPoint] = field(default_factory=list)
    viewer_tz: Optional[str] = None
    description: str = ""
    mailbox: str = "investigator@example.test"
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TimeDisplay:
    """A concrete slot rendered in a display timezone."""

    zone: str
    wall: datetime          # naive wall time in ``zone``
    utc: datetime           # aware UTC instant
    offset_minutes: int
    abbr: str
    pass_label: str         # unique | early | late

    @property
    def date(self) -> date:
        return self.wall.date()

    def wall_iso(self) -> str:
        return self.wall.isoformat()

    def offset_text(self) -> str:
        sign = "+" if self.offset_minutes >= 0 else "-"
        minutes = abs(self.offset_minutes)
        return f"UTC{sign}{minutes // 60:02d}:{minutes % 60:02d}"


@dataclass
class CandidateView:
    """One possible rendered version of an occurrence."""

    status: Status
    mail_id: str                  # representative mail for this body
    mail_ids: list[str]           # all mails carrying this exact body
    fingerprint: str
    display: TimeDisplay
    source_zone: str
    source_wall: datetime         # naive wall in the event's own zone
    end_display: Optional[TimeDisplay] = None
    duration_minutes: int = 60

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "status_cn": self.status.label_cn,
            "mail_id": self.mail_id,
            "mail_ids": list(self.mail_ids),
            "body_fingerprint": self.fingerprint,
            "display_time": self.display.wall.isoformat(),
            "display_end_time": self.end_display.wall.isoformat() if self.end_display else None,
            "duration_minutes": self.duration_minutes,
            "display_tz": self.display.zone,
            "display_offset": self.display.offset_text(),
            "display_abbr": self.display.abbr,
            "utc": self.display.utc.isoformat(),
            "end_utc": self.end_display.utc.isoformat() if self.end_display else None,
            "overlap_pass": self.display.pass_label,
            "source_local": self.source_wall.isoformat(),
            "source_tz": self.source_zone,
        }


@dataclass
class DecisionEvent:
    """Adjudication of one email (or the baseline invitation) at an as-of time."""

    mail_id: str
    role: str                # "series_invite" | "update"
    kind: str                # "invite" | "reschedule" | "cancel"
    seq: int
    received_at: datetime
    visible: bool
    decision: str            # one of DECISION_* constants
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mail_id": self.mail_id,
            "role": self.role,
            "kind": self.kind,
            "seq": self.seq,
            "received_at": self.received_at.isoformat(),
            "visible_at_as_of": self.visible,
            "decision": self.decision,
            "detail": self.detail,
        }


@dataclass
class Outcome:
    """A resolved body version before display-zone rendering."""

    status: Status
    mail_id: str
    mail_ids: list[str]
    fingerprint: str
    slot_utc: datetime
    end_utc: datetime
    source_zone: str
    source_wall: datetime
    seq: int
    duration_minutes: int = 60


@dataclass
class IdentityTrace:
    """Full version adjudication for one occurrence identity at one instant."""

    identity_key: str
    series_id: str
    title: str
    occurrence_index: int
    original_zone: str
    original_wall: datetime
    as_of: datetime
    resolution: str          # "effective" | "ambiguous_same_seq" | "not_visible"
    status: Optional[Status]
    effective_mail_id: Optional[str]
    effective_mail_ids: list[str]
    outcomes: list[Outcome]
    events: list[DecisionEvent]
    explanation: str
    has_targeting_mail: bool = False

    def display_candidates(self, registry: TimezoneRegistry,
                           display_tz: str) -> list[CandidateView]:
        result: list[CandidateView] = []
        for outcome in self.outcomes:
            wall, rule = registry.utc_to_wall(display_tz, outcome.slot_utc)
            display = TimeDisplay(
                zone=display_tz,
                wall=wall,
                utc=outcome.slot_utc.astimezone(),
                offset_minutes=rule.offset_minutes,
                abbr=rule.abbr,
                pass_label="unique",
            )
            end_wall, end_rule = registry.utc_to_wall(display_tz, outcome.end_utc)
            end_display = TimeDisplay(
                zone=display_tz,
                wall=end_wall,
                utc=outcome.end_utc.astimezone(),
                offset_minutes=end_rule.offset_minutes,
                abbr=end_rule.abbr,
                pass_label="unique",
            )
            result.append(CandidateView(
                status=outcome.status,
                mail_id=outcome.mail_id,
                mail_ids=list(outcome.mail_ids),
                fingerprint=outcome.fingerprint,
                display=display,
                end_display=end_display,
                duration_minutes=outcome.duration_minutes,
                source_zone=outcome.source_zone,
                source_wall=outcome.source_wall,
            ))
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity_key,
            "series_id": self.series_id,
            "title": self.title,
            "occurrence_index": self.occurrence_index,
            "original_local": self.original_wall.isoformat(),
            "original_tz": self.original_zone,
            "as_of": self.as_of.isoformat(),
            "resolution": self.resolution,
            "status": self.status.value if self.status else None,
            "effective_mail_id": self.effective_mail_id,
            "effective_mail_ids": list(self.effective_mail_ids),
            "explanation": self.explanation,
            "events": [e.to_dict() for e in self.events],
        }


@dataclass
class SessionView:
    """One concrete row in the requested date's calendar view."""

    identity_key: str
    series_id: str
    title: str
    occurrence_index: int
    original_zone: str
    original_wall: datetime
    query_date: date
    display_tz: str
    status: Status
    mail_id: Optional[str]
    mail_ids: list[str]
    display: Optional[TimeDisplay]
    candidates: list[CandidateView]
    trace: IdentityTrace
    end_display: Optional[TimeDisplay] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_date": self.query_date.isoformat(),
            "display_tz": self.display_tz,
            "identity": self.identity_key,
            "series_id": self.series_id,
            "title": self.title,
            "occurrence_index": self.occurrence_index,
            "original_local": self.original_wall.isoformat(),
            "original_tz": self.original_zone,
            "status": self.status.value,
            "status_cn": self.status.label_cn,
            "mail_id": self.mail_id,
            "mail_ids": list(self.mail_ids),
            "display_time": self.display.wall.isoformat() if self.display else None,
            "display_end_time": self.end_display.wall.isoformat() if self.end_display else None,
            "display_offset": self.display.offset_text() if self.display else None,
            "display_abbr": self.display.abbr if self.display else None,
            "utc": self.display.utc.isoformat() if self.display else None,
            "candidates": [c.to_dict() for c in self.candidates],
            "explanation": self.trace.explanation,
        }


@dataclass
class IdentityReview:
    """An identity connected to the queried date but not rendered as a row.

    Typical case: the session was rescheduled to another date, so it is absent
    from this date's calendar; the review still explains the adjudication of
    the mails that referenced the date's original slot (including a late stale
    withdrawal).
    """

    identity_key: str
    series_id: str
    title: str
    original_wall: datetime
    original_zone: str
    appears_on_query_date: bool
    display_dates: list[date]
    trace: IdentityTrace

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity_key,
            "series_id": self.series_id,
            "title": self.title,
            "original_local": self.original_wall.isoformat(),
            "original_tz": self.original_zone,
            "appears_on_query_date": self.appears_on_query_date,
            "display_dates": [d.isoformat() for d in self.display_dates],
            "trace": self.trace.to_dict(),
        }


@dataclass
class DayView:
    """The answer for one (date, as-of instant, display timezone)."""

    query_date: date
    display_tz: str
    as_of: datetime
    sessions: list[SessionView]
    reviews: list[IdentityReview]
    traces: list[IdentityTrace]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_date": self.query_date.isoformat(),
            "display_tz": self.display_tz,
            "as_of": self.as_of.isoformat(),
            "session_count": len(self.sessions),
            "sessions": [s.to_dict() for s in self.sessions],
            "related_reviews": [r.to_dict() for r in self.reviews],
        }


@dataclass
class SealSnapshot:
    """Reconstructed mailbox state at one archive/seal checkpoint."""

    seal_id: str
    sealed_at: datetime
    note: str
    traces: list[IdentityTrace]

    def summary_rows(self) -> list[dict[str, Any]]:
        rows = []
        for tr in self.traces:
            rows.append({
                "identity": tr.identity_key,
                "series_id": tr.series_id,
                "resolution": tr.resolution,
                "status": tr.status.value if tr.status else None,
                "effective_mail_id": tr.effective_mail_id,
                "decisions": {e.mail_id: e.decision for e in tr.events},
            })
        return rows

    def to_dict(self) -> dict[str, Any]:
        return {
            "seal_id": self.seal_id,
            "sealed_at": self.sealed_at.isoformat(),
            "note": self.note,
            "rows": self.summary_rows(),
        }
