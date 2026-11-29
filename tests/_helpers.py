"""Shared helpers for the acceptance test-suite."""

from __future__ import annotations

import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from thumbaudit import (  # noqa: E402
    CacheEntry,
    Grant,
    LockScreen,
    Redact,
    Rename,
    Scenario,
    Session,
    Thumbnail,
    ThumbnailArrival,
    UnlockScreen,
    Window,
)

__all__ = [
    "CacheEntry",
    "Grant",
    "LockScreen",
    "Redact",
    "Rename",
    "Scenario",
    "Session",
    "Thumbnail",
    "ThumbnailArrival",
    "UnlockScreen",
    "Window",
]


def public_thumb(thumb_id: str, source: str, *, w: int = 320, h: int = 180) -> Thumbnail:
    return Thumbnail(thumb_id, w, h, source)


def restricted_thumb(thumb_id: str, source: str, *, w: int = 320, h: int = 180) -> Thumbnail:
    return Thumbnail(thumb_id, w, h, source, sensitivity="restricted")


def redacted_thumb(thumb_id: str, source: str, origin: str) -> Thumbnail:
    return Thumbnail(
        thumb_id, 16, 16, source, sensitivity="public", redacted=True, redacted_from=origin
    )
