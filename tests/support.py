"""Shared helpers for the test-suite.

All data here is synthetic and local; nothing is fetched.  Times are written in
explicit ISO-8601 form with offsets so the fixtures read the same as the
invoices they model.
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def I(text: str) -> datetime:
    """Parse an ISO-8601 instant (``Z`` accepted)."""
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def D(text: str) -> date:
    return date.fromisoformat(text)
