"""Shared helpers: error type and time normalization.

All time values are normalized to comparable numeric epochs.  Numeric values
are treated as POSIX timestamps; strings are parsed as ISO-8601 (a trailing
``Z`` is accepted as UTC).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class PlannerError(ValueError):
    """Raised for malformed input or an unsatisfiable planning request."""


def to_epoch(value: Any, field_name: str) -> float:
    """Normalize a time value to a numeric epoch.

    - ``int``/``float``: interpreted directly as a POSIX timestamp.
    - ``str``: ISO-8601; naive datetimes are assumed to be UTC.
    """

    if isinstance(value, bool):
        raise PlannerError(f"{field_name}: boolean is not a valid time value")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise PlannerError(
                f"{field_name}: unparseable ISO-8601 time {value!r}"
            ) from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    raise PlannerError(
        f"{field_name}: expected numeric epoch or ISO-8601 string, got {type(value).__name__}"
    )
