"""replay_invites — 按封存/接收时点回放会议邀请与撤回邮件。

Public API (see README.md for the full guide):

* :class:`~replay_invites.timezones.TimezoneRegistry` /
  :class:`~replay_invites.timezones.ZoneTable` — explicit offset conversion
  tables with DST overlap ``early``/``late`` resolution.
* :class:`~replay_invites.model.SeriesSpec` /
  :class:`~replay_invites.model.MailMessage` /
  :class:`~replay_invites.model.Dataset` — input model.
* :class:`~replay_invites.engine.ReplayEngine` — generation, visibility and
  sequence adjudication; :meth:`ReplayEngine.day_view` answers a date query and
  :meth:`ReplayEngine.seal_timeline` replays archive checkpoints.
* :func:`~replay_invites.io.load_dataset` /
  :func:`~replay_invites.io.dataset_from_dict` — JSON / dict loading.
"""

from .engine import ReplayEngine, ReplayState
from .io import dataset_from_dict, dump_jsonable, load_dataset
from .model import (
    CandidateView,
    Dataset,
    DayView,
    IdentityReview,
    IdentityTrace,
    MailMessage,
    SealPoint,
    SealSnapshot,
    SessionView,
    SeriesSpec,
    Status,
    TimeDisplay,
)
from .report import (
    render_day_view,
    render_mail_explanation,
    render_seal_timeline,
    render_trace_report,
)
from .timezones import (
    LocalTimeGapError,
    OffsetRule,
    ResolvedInstant,
    TimezoneRegistry,
    UnknownZoneError,
    ZoneTable,
    coerce_instant,
    parse_iso_instant,
    parse_naive_local,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "ReplayEngine",
    "ReplayState",
    "load_dataset",
    "dataset_from_dict",
    "dump_jsonable",
    "TimezoneRegistry",
    "ZoneTable",
    "OffsetRule",
    "ResolvedInstant",
    "LocalTimeGapError",
    "UnknownZoneError",
    "coerce_instant",
    "parse_iso_instant",
    "parse_naive_local",
    "SeriesSpec",
    "MailMessage",
    "SealPoint",
    "Dataset",
    "Status",
    "TimeDisplay",
    "CandidateView",
    "IdentityTrace",
    "IdentityReview",
    "SessionView",
    "DayView",
    "SealSnapshot",
    "render_day_view",
    "render_seal_timeline",
    "render_trace_report",
    "render_mail_explanation",
]
