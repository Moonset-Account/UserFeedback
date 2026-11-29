"""Report types produced by the verification engine.

All types are frozen dataclasses with stable, sorted contents so that reports
can be asserted on directly in tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Reason codes used in :class:`Exclusion`.
REASON_EXPIRES_BEFORE_WINDOW_END = "expires_before_window_end"
REASON_LEAVES_BEFORE_WINDOW_END = "leaves_before_window_end"
REASON_NO_SUPPLY_SITE = "no_supply_site"
REASON_OUT_OF_RADIUS = "out_of_radius"
REASON_NO_BORROW_LINK = "no_borrow_link"
REASON_NO_QUALIFICATION = "no_qualification"
REASON_NOT_READY_IN_TIME = "not_ready_in_time"
REASON_ALLOCATED_ELSEWHERE = "allocated_elsewhere"


@dataclass(frozen=True, order=True)
class AssignedPart:
    """A part allocated to one required position of an area."""

    part_id: str
    supplier: str
    lead_time: int
    ready_at: int
    via_borrow: bool
    area_id: str = ""


@dataclass(frozen=True, order=True)
class Exclusion:
    """Why a part did not cover a required position of an area.

    ``reason`` is one of the ``REASON_*`` constants; ``detail`` is a stable,
    human-readable explanation used by the CLI and the README examples.
    ``earliest_ready`` is the earliest instant the part could become ready at
    the area through a legal route, when one exists.
    """

    part_id: str
    reason: str
    detail: str
    earliest_ready: int | None = None


@dataclass(frozen=True, order=True)
class AreaCoverage:
    """Coverage result for one service area within one window."""

    area_id: str
    required: int
    covered: int
    shortfall: int
    missing_positions: tuple[int, ...]
    assigned: tuple[AssignedPart, ...]
    excluded: tuple[Exclusion, ...]
    earliest_recoverable_at: int | None

    @property
    def fully_covered(self) -> bool:
        return self.shortfall == 0


@dataclass(frozen=True, order=True)
class WindowReport:
    """Verification result for one service window.

    ``earliest_recoverable_at`` is ``window.start`` when the window is fully
    covered at its start.  Otherwise it is the earliest instant ``t`` with
    ``start < t < end`` at which *all* areas could be covered jointly, or
    ``None`` when no instant inside the window can cover the whole demand (for
    example when every route finishes only after ``end``).
    """

    window_id: str
    start: int
    end: int
    covered: bool
    total_required: int
    total_covered: int
    earliest_recoverable_at: int | None
    areas: tuple[AreaCoverage, ...]

    def area(self, area_id: str) -> AreaCoverage:
        for coverage in self.areas:
            if coverage.area_id == area_id:
                return coverage
        raise KeyError(area_id)

    @property
    def shortfall(self) -> int:
        return self.total_required - self.total_covered


@dataclass(frozen=True, order=True)
class VerificationReport:
    """Top-level report over every window in the scenario."""

    windows: tuple[WindowReport, ...]
    notes: tuple[str, ...] = field(default=())

    def window(self, window_id: str) -> WindowReport:
        for report in self.windows:
            if report.window_id == window_id:
                return report
        raise KeyError(window_id)

    @property
    def fully_covered(self) -> bool:
        return all(window.covered for window in self.windows)


def format_report(report: VerificationReport) -> str:
    """Render a human-readable explanation of a verification report."""
    lines: list[str] = []
    for window in report.windows:
        status = "OK" if window.covered else "SHORT"
        lines.append(
            f"window {window.window_id} [{window.start}, {window.end}) "
            f"{status}: {window.total_covered}/{window.total_required} ready"
        )
        if not window.covered:
            recovery = (
                f"earliest joint recovery at {window.earliest_recoverable_at}"
                if window.earliest_recoverable_at is not None
                else "no instant can satisfy this window"
            )
            lines.append(f"  {recovery}")
        for area in window.areas:
            lines.append(
                f"  area {area.area_id}: {area.covered}/{area.required} ready, "
                f"shortfall {area.shortfall}"
            )
            if area.missing_positions:
                lines.append(
                    "    missing positions: "
                    + ", ".join(str(index) for index in area.missing_positions)
                )
            if area.earliest_recoverable_at is not None and not area.fully_covered:
                lines.append(
                    f"    this area alone could recover at "
                    f"{area.earliest_recoverable_at}"
                )
            for assigned in area.assigned:
                route = (
                    f"borrowed from {assigned.supplier}, lead {assigned.lead_time}h"
                    if assigned.via_borrow
                    else f"stationed at {assigned.supplier}"
                )
                lines.append(
                    f"    + {assigned.part_id} ({route}, ready {assigned.ready_at})"
                )
            for excluded in area.excluded:
                ready = (
                    f" (earliest legal ready {excluded.earliest_ready})"
                    if excluded.earliest_ready is not None
                    else ""
                )
                lines.append(
                    f"    - {excluded.part_id}: {excluded.reason}{ready} "
                    f"-- {excluded.detail}"
                )
    for note in report.notes:
        lines.append(f"note: {note}")
    return "\n".join(lines)
