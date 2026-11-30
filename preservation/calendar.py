"""Working-day calendars.

Each institution has its own calendar expressed in *its own* local zone.  A
calendar answers one question about a local civil date:

    is this date a working day for this institution?

and nothing else.  The engine is responsible for the fact that "does an instant
fall on a working day" is only meaningful *in the institution's zone* — a
directive effective Monday 08:00 UTC may still be Saturday in the issuing
office's timezone, and that must be resolved against the issuer's calendar.

A calendar is a plain value object with explicit, recomputable data:

* ``weekend``   – set of weekday numbers treated as non-working (0=Monday .. 6=Sunday)
* ``holidays``  – set of local ISO dates that are closed
* ``makeup_workdays`` – set of local ISO dates that are *open despite* being a
  weekend (the classic weekend-shift "temporary working day")
* ``extra_closures`` – set of local ISO dates closed for an exceptional reason
  (e.g. a late-arriving receipt triggers a closure); same effect as a holiday
  but tracked separately so reports can explain *why*.

Precedence is explicit and deliberate: ``makeup_workdays`` beats ``weekend``;
``holidays``/``extra_closures`` beat ``makeup_workdays``.  That means a date
listed both as a holiday and a makeup day is *closed* — the conservative
reading, since a closure has to be positively established while a makeup day is
an explicit administrative act.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

from .errors import DataError, InputError


def _as_date(value, what: str) -> date:
    if isinstance(value, date):
        # datetime is a subclass of date; accept only pure dates to avoid hiding
        # a time component that would silently pick the wrong civil day.
        if value.__class__ is date:
            return value
        raise InputError("bad_date", f"{what}: expected a date, got {type(value).__name__}")
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise InputError("bad_date", f"{what}: not an ISO date: {value!r}") from exc
    raise InputError("bad_date", f"{what}: expected date or ISO string, got {type(value).__name__}")


def _dates(values: Optional[Iterable], what: str) -> frozenset:
    if values is None:
        return frozenset()
    return frozenset(_as_date(v, what) for v in values)


@dataclass(frozen=True)
class Calendar:
    """An institution's working-day calendar (data only, no clock)."""

    calendar_id: str
    weekend: frozenset = field(default_factory=lambda: frozenset({5, 6}))
    holidays: frozenset = field(default_factory=frozenset)
    makeup_workdays: frozenset = field(default_factory=frozenset)
    extra_closures: frozenset = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "weekend", frozenset(int(w) for w in self.weekend))
        bad = [w for w in self.weekend if w < 0 or w > 6]
        if bad:
            raise DataError("bad_weekend", f"calendar {self.calendar_id!r}: weekday out of range {bad}")
        object.__setattr__(self, "holidays", _dates(self.holidays, f"{self.calendar_id}.holidays"))
        object.__setattr__(
            self, "makeup_workdays", _dates(self.makeup_workdays, f"{self.calendar_id}.makeup_workdays")
        )
        object.__setattr__(
            self, "extra_closures", _dates(self.extra_closures, f"{self.calendar_id}.extra_closures")
        )

    # -- the single predicate -------------------------------------------------
    def is_working_day(self, day: date) -> bool:
        if day in self.holidays or day in self.extra_closures:
            return False
        if day in self.makeup_workdays:
            return True
        return day.weekday() not in self.weekend

    def next_working_day(self, day: date) -> date:
        """First working day on/after ``day``."""
        cursor = day
        for _ in range(366 * 40):  # a bounded, defensible horizon
            if self.is_working_day(cursor):
                return cursor
            cursor = date.fromordinal(cursor.toordinal() + 1)
        raise DataError(
            "calendar_exhausted",
            f"calendar {self.calendar_id!r} has no working day within 40 years of {day}",
        )

    def describe(self) -> dict:
        return {
            "calendar_id": self.calendar_id,
            "weekend": sorted(self.weekend),
            "holidays": sorted(d.isoformat() for d in self.holidays),
            "makeup_workdays": sorted(d.isoformat() for d in self.makeup_workdays),
            "extra_closures": sorted(d.isoformat() for d in self.extra_closures),
        }


def default_calendar(calendar_id: str = "standard") -> Calendar:
    """Mon–Fri calendar with no special dates."""
    return Calendar(calendar_id=calendar_id, weekend=frozenset({5, 6}))
