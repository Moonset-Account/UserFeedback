"""Shared helpers for the indexguard tests."""

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import indexguard as ig  # noqa: E402

D = dt.date


def q4_calendar():
    """Q4 2026: Mon-Fri plus the adjusted working Saturday 2026-10-10."""
    return ig.BusinessCalendar.weekdays(D(2026, 10, 1), D(2026, 12, 31), D(2026, 10, 10))


def iso(dates):
    return [d.isoformat() for d in dates]
