"""Instant parsing / formatting helpers.

Conventions used across the library
-----------------------------------
* Every instant is stored as an **aware** ``datetime`` (canonical: UTC).  Naive
  datetimes are rejected: a wall clock without a zone cannot be ordered against
  another institution's notices, and guessing is exactly the bug the spec is
  about.
* Instants remain *comparable* on the timeline; civil fairness (day boundaries,
  working calendars) is only ever applied inside a single institution's own
  zone, re-derived from the zone name at every evaluation so historical
  playback does not depend on machine-local data.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import InputError, NaiveTimestampError, UnknownTimezoneError

UTC = timezone.utc


def resolve_zone(tz: str) -> ZoneInfo:
    """Return the IANA zone ``tz`` or raise :class:`UnknownTimezoneError`."""
    if not isinstance(tz, str) or not tz:
        raise UnknownTimezoneError(str(tz))
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:  # pragma: no cover
        raise UnknownTimezoneError(tz) from exc


def parse_instant(value: Union[datetime, str, None], field: str = "instant") -> "datetime | None":
    """Coerce ``value`` to an aware datetime.

    Accepted forms: aware ``datetime``, ISO-8601 string with offset (``Z``
    accepted).  A bare date is interpreted as ``00:00:00`` in UTC and is only
    meaningful for coarse test data; the caller is responsible for passing real
    instants for directives.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise NaiveTimestampError(field)
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z") or text.endswith("z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise InputError("bad_instant", f"{field}: not an ISO-8601 instant: {value!r}") from exc
        if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
            raise NaiveTimestampError(field)
        return parsed
    raise InputError("bad_instant", f"{field}: expected datetime or ISO-8601 string, got {type(value).__name__}")


def canonical(instant: datetime) -> datetime:
    """Normalise to a UTC-aware datetime (keeps microsecond precision)."""
    return instant.astimezone(UTC)


def instant_text(instant: "datetime | None") -> "str | None":
    """Format an instant as stable UTC ISO-8601, or ``None`` for open-ended."""
    if instant is None:
        return None
    return canonical(instant).isoformat()


def instant_key(instant: "datetime | None"):
    """Sort key placing ``None`` (open-ended / pre-history) first."""
    return (0, 0.0) if instant is None else (1, canonical(instant).timestamp())


def aware_in(instant: datetime, tz: ZoneInfo) -> datetime:
    """Re-express an instant in ``tz`` (never shifts the instant itself)."""
    return instant.astimezone(tz)
