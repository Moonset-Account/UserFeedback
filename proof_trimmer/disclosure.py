"""Disclosure ladder.

The disclosure level of a package states how far it may travel.  A trimmer run
carries an *export ceiling* (the furthest level that may leave the
organisation); any package above the ceiling can never be selected.  Levels are
ordered, so ``public < partner < internal`` and a ceiling of ``partner`` admits
both ``public`` and ``partner`` packages.

Keeping this in one place means the selector and the gap diagnostics always
agree on what "exportable" means.
"""

from __future__ import annotations

DISCLOSURE_ORDER = ("public", "partner", "internal")
DISCLOSURE_RANK = {level: rank for rank, level in enumerate(DISCLOSURE_ORDER)}


def check_level(level: str, where: str = "disclosure") -> str:
    from .model import TrimmingError

    if not isinstance(level, str) or level not in DISCLOSURE_RANK:
        raise TrimmingError(
            f"{where} must be one of {list(DISCLOSURE_ORDER)}, got {level!r}"
        )
    return level


def is_exportable(level: str, ceiling: str) -> bool:
    return DISCLOSURE_RANK[level] <= DISCLOSURE_RANK[ceiling]


def exported_level(package_level: str, ceiling: str) -> str:
    """The level at which ``package_level`` leaves.

    A package may be disclosed no further than its own level, so a package
    declared ``public`` stays public even when the ceiling is ``partner``.
    """
    return package_level if DISCLOSURE_RANK[package_level] < DISCLOSURE_RANK[ceiling] else ceiling
