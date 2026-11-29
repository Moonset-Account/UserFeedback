"""Human-readable and machine-readable audit reports."""

from __future__ import annotations

import json
from typing import Collection

from .replay import CacheObservation, ReplayResult


def render_report(result: ReplayResult, *, ticks: Collection[int] | None = None) -> str:
    """Render a deterministic text report.

    ``ticks`` limits the visible-range timeline; leaks and the summary always
    cover the full replay.
    """
    scenario = result.scenario
    lines: list[str] = []
    lines.append(f"scenario: {scenario.name}")
    lines.append(f"ticks replayed: 0..{scenario.tick_limit}")
    lines.append("")

    lines.append("== timeline (visible thumbnails per tick) ==")
    selected = sorted(set(ticks)) if ticks is not None else list(result.ticks)
    for tick in selected:
        visible = [o for o in result.at(tick) if o.visible]
        if not visible:
            lines.append(f"  t={tick:<3} (nothing visible)")
            continue
        parts = [
            f"{o.cache_id}/{o.entry_id}->{o.thumbnail_id}"
            f"{' (redacted)' if o.redacted else ''}"
            f" [viewer={o.viewer_session_id}]"
            for o in visible
        ]
        lines.append(f"  t={tick:<3} " + ", ".join(parts))
    lines.append("")

    lines.append("== leaks (visible across a session boundary) ==")
    if not result.leaks:
        lines.append("  none")
    for leak in result.leaks:
        lines.append(
            f"  {leak.cache_id}/{leak.entry_id}: {leak.origin_thumbnail_id}"
            f" -> {leak.thumbnail_id}"
            f" | provenance={leak.provenance_session_id}"
            f" | viewer={leak.viewer_session_id}"
            f" | first_tick={leak.first_tick}"
            f" | ticks={_compact_ticks(leak.ticks)}"
        )
    lines.append("")

    lines.append("== per-cache summary ==")
    for cache_id in sorted({e.cache_id for e in scenario.caches}):
        entries = [e for e in scenario.caches if e.cache_id == cache_id]
        lines.append(f"  {cache_id}: {len(entries)} entr"
                     f"{'y' if len(entries) == 1 else 'ies'}")
        for entry in entries:
            timeline = result.entry_timeline(cache_id, entry.entry_id)
            leak_ticks = sum(1 for o in timeline if o.leak)
            hidden = sum(1 for o in timeline if not o.visible)
            lines.append(
                f"    {entry.entry_id}: observed={len(timeline)} "
                f"hidden={hidden} leak_ticks={leak_ticks}"
            )
    return "\n".join(lines) + "\n"


def _compact_ticks(ticks: Collection[int]) -> str:
    ordered = sorted(set(ticks))
    if not ordered:
        return "-"
    runs: list[tuple[int, int]] = []
    start = prev = ordered[0]
    for tick in ordered[1:]:
        if tick == prev + 1:
            prev = tick
            continue
        runs.append((start, prev))
        start = prev = tick
    runs.append((start, prev))
    return ",".join(
        str(a) if a == b else f"{a}-{b}" for a, b in runs
    )


def result_to_json(result: ReplayResult, *, indent: int | None = 2) -> str:
    return json.dumps(result.to_dict(), indent=indent, sort_keys=True)


def hidden_reasons(observations: Collection[CacheObservation]) -> dict[str, int]:
    """Count hidden observations by reason (useful for assertions/debugging)."""
    counts: dict[str, int] = {}
    for obs in observations:
        if obs.hidden_reason is not None:
            counts[obs.hidden_reason] = counts.get(obs.hidden_reason, 0) + 1
    return counts
