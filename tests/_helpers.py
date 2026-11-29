"""Shared fixtures and helpers for the keepalive merge tests.

All data here is synthetic and generated locally; nothing performs I/O.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the package importable no matter where unittest is started from.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from keepalive_merge import (  # noqa: E402  re-exported for the tests
    MODULUS,
    Generation,
    LinkReport,
    MergeInputError,
    Packet,
    ProbeGroup,
    merge_probe_groups,
    resolve_period,
)

__all__ = [
    "MODULUS",
    "Generation",
    "LinkReport",
    "MergeInputError",
    "Packet",
    "ProbeGroup",
    "merge_probe_groups",
    "resolve_period",
    "packets",
    "single_link",
    "single_group",
    "reasons",
    "decisions",
]


def packets(*period_seqs, start_mono: float = 0.0) -> tuple:
    """Build packets from wire period numbers, 1.0 apart in receive time."""
    return tuple(Packet(seq, start_mono + float(i)) for i, seq in enumerate(period_seqs))


def single_link(report: LinkReport, generations, name: str = "probe") -> ProbeGroup:
    return ProbeGroup(name=name, boot_generations=tuple(generations), links=(report,))


def single_group(links, generations, name: str = "probe") -> ProbeGroup:
    return ProbeGroup(name=name, boot_generations=tuple(generations), links=tuple(links))


def decisions(merge) -> dict:
    """``{period: decision}`` for one GroupMerge."""
    return {period: merge.trace(period)["decision"] for period in sorted(merge.basis)}


def reasons(merge) -> dict:
    return {period: merge.trace(period)["reason"] for period in sorted(merge.basis)}
