"""Registration-locale time windows, including spans that cross midnight.

A window in a manifest is written as two *local* date-time strings plus
the name of the registration locale (an IANA zone such as
``Asia/Shanghai`` or an explicit UTC offset such as ``+08:00``).

"Crossing midnight is interpreted in the registration locale" means:

* the two strings are read as local clock readings in that locale, never
  as UTC;
* if the end reads earlier than (or equal to) the start on the same local
  date, the end belongs to the following local day, so
  ``2026-11-30 22:00 -> 02:00`` lasts four hours of real time;
* the real length is computed from UTC instants, so a daylight-saving
  transition inside the span is honoured rather than assumed to be a
  nominal clock difference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

try:  # pragma: no cover - exercised implicitly on 3.11
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]

from .errors import ParseError

_OFFSET_RE = re.compile(r"^(?P<sign>[+-])(?P<hours>\d{2}):?(?P<minutes>\d{2})$")


def resolve_locale(name: Any, *, path: str | None = None) -> tzinfo:
    """Resolve a registration-locale name to a ``tzinfo``.

    Accepts IANA names (``Asia/Shanghai``), ``UTC`` and explicit offsets
    written as ``+08:00`` / ``-0530``.  The locale is used for every
    window that names it, so crossing-midnight arithmetic and any
    daylight-saving rules come from the registration locale itself.
    """

    if not isinstance(name, str) or not name.strip():
        raise ParseError("registration locale must be a non-empty string", path=path)
    name = name.strip()
    if name.upper() == "UTC":
        return timezone.utc
    match = _OFFSET_RE.match(name)
    if match:
        sign = 1 if match.group("sign") == "+" else -1
        hours = int(match.group("hours"))
        minutes = int(match.group("minutes"))
        if hours > 23 or minutes > 59:
            raise ParseError(f"invalid UTC offset {name!r}", path=path)
        return timezone(sign * timedelta(hours=hours, minutes=minutes))
    if ZoneInfo is None:  # pragma: no cover - only on ancient interpreters
        raise ParseError("zoneinfo is unavailable on this interpreter", path=path)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ParseError(f"unknown registration locale {name!r}", path=path) from exc


def _parse_local(text: Any, *, path: str | None = None) -> datetime:
    if not isinstance(text, str):
        raise ParseError("window bound must be a local date-time string", path=path)
    raw = text.strip()
    if not raw:
        raise ParseError("window bound must not be empty", path=path)
    candidate = raw.replace("Z", "+00:00") if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ParseError(
            f"window bound {text!r} is not an ISO-8601 local date-time", path=path
        ) from exc
    if parsed.tzinfo is not None:
        raise ParseError(
            f"window bound {text!r} must be local wall-clock time without an offset; "
            "the registration locale supplies the offset",
            path=path,
        )
    return parsed


@dataclass(frozen=True)
class Window:
    """A half-open [start_utc, end_utc) interval of real time.

    The original local readings are kept for reporting; membership
    tests always use the resolved UTC instants.
    """

    locale: str
    start_local: datetime
    end_local: datetime
    start_utc: datetime
    end_utc: datetime

    @property
    def crossed_midnight(self) -> bool:
        return self.end_local.date() > self.start_local.date()

    @property
    def duration(self) -> timedelta:
        return self.end_utc - self.start_utc

    def contains(self, moment: datetime) -> bool:
        return self.start_utc <= moment < self.end_utc

    def as_dict(self) -> dict[str, str]:
        return {
            "locale": self.locale,
            "start_local": self.start_local.isoformat(),
            "end_local": self.end_local.isoformat(),
            "start_utc": self.start_utc.isoformat(),
            "end_utc": self.end_utc.isoformat(),
        }


def _looks_like_time_only(text: str) -> bool:
    """True for a bare clock reading such as ``02:00`` or ``02:00:30``."""

    head = text.strip().split("+")[0]
    if "T" in head or " " in head:
        return False
    parts = head.split(":")
    return 2 <= len(parts) <= 3 and all(p.isdigit() for p in parts)


def build_window(
    data: Any, *, path: str | None = None, default_locale: str | None = None
) -> Window:
    """Build a :class:`Window` from a parsed manifest record.

    A record may omit ``locale`` when a fallback (the book's
    ``default_locale``) is supplied.
    """

    if not isinstance(data, dict):
        raise ParseError("window must be an object", path=path)
    extra = set(data) - {"locale", "start", "end"}
    if extra:
        raise ParseError(f"unknown window key(s) {sorted(extra)}", path=path)
    for key in ("start", "end"):
        if key not in data:
            raise ParseError(f"window is missing {key!r}", path=path)

    if "locale" in data and data["locale"] is not None:
        locale_name = str(data["locale"]).strip()
    elif default_locale:
        locale_name = default_locale
    else:
        raise ParseError("window needs a registration locale", path=path)
    if not locale_name:
        raise ParseError("window locale must not be blank", path=path)

    zone = resolve_locale(locale_name, path=path)
    raw_start = data["start"]
    raw_end = data["end"]

    if (
        isinstance(raw_start, str)
        and isinstance(raw_end, str)
        and _looks_like_time_only(raw_end)
        and not _looks_like_time_only(raw_start)
    ):
        # A torn stub often keeps the date only once; the end's bare clock
        # reading borrows the start's date.
        raw_end = f"{raw_start.strip().split('T')[0].split(' ')[0]} {raw_end.strip()}"

    start_local = _parse_local(raw_start, path=path)
    end_local = _parse_local(raw_end, path=path)

    if end_local <= start_local:
        # The end does not read later on the clock: it is the next local
        # day (equal bounds denote a full local day).
        end_local = end_local + timedelta(days=1)

    start_utc = start_local.replace(tzinfo=zone).astimezone(timezone.utc)
    end_utc = end_local.replace(tzinfo=zone).astimezone(timezone.utc)

    if end_utc <= start_utc:
        raise ParseError(
            "window must be longer than zero after applying the registration locale",
            path=path,
        )
    return Window(
        locale=locale_name,
        start_local=start_local,
        end_local=end_local,
        start_utc=start_utc,
        end_utc=end_utc,
    )


def parse_moment(text: Any, *, locale: tzinfo | None = None, path: str | None = None) -> datetime:
    """Parse an absolute instant used by confirmed receipts.

    Accepts an ISO-8601 value with an explicit offset or ``Z``.  A bare
    local reading is only accepted when a ``locale`` is supplied, because
    otherwise the instant would be ambiguous.
    """

    if not isinstance(text, str) or not text.strip():
        raise ParseError("receipt instant must be a non-empty ISO-8601 string", path=path)
    raw = text.strip()
    candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ParseError(f"receipt instant {text!r} is not ISO-8601", path=path) from exc
    if parsed.tzinfo is None:
        if locale is None:
            raise ParseError(
                f"receipt instant {text!r} has no offset and no registration locale", path=path
            )
        parsed = parsed.replace(tzinfo=locale)
    return parsed.astimezone(timezone.utc)
