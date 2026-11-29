"""Verification engine.

For every service window the engine answers:

1. At the window start, can every listed area be brought to its required
   number of certified spare parts (the *readiness deadline*)?
2. If not, exactly which required positions are missing, and why did each
   candidate part fail to fill one?
3. What is the earliest instant at which the whole window could be covered
   (*earliest recoverable time*), or ``None`` if the demand can never be met?

Coverage is computed **jointly** across all areas in a window: one physical
part fills at most one required position.  This is what prevents two areas
from each seeing the same spare in their own ledger (or both reaching the same
depot inside its support radius) and both counting it.  Windows are independent
readiness snapshots and may reuse parts.

Coverage rule
-------------
A part covers a required position in window ``[start, end)`` when all hold:

* it is certified for the whole window, i.e. ``expires_at() >= end``;
* it is stationed at the area (or can be delivered there) by the readiness
  instant being tested;
* it stays at the area (or at the supplier, for a loan) through ``end`` -- a
  scheduled transport that departs before ``end`` invalidates the route.

A *borrowed* route additionally needs the supplier within the area's support
radius, an allowed borrow relation, an inspection qualification for the part
class and enough time for travel + area preparation + inspection.

Availability and transport
--------------------------
While a part is in transit it is available at no site at all.  It keeps its
origin *ownership* (the origin ledger still lists it) and the destination
ledger may claim receipt early, but neither claim makes it immediately usable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import results
from .errors import ScenarioError
from .model import (
    Part,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    TransferReceipt,
)
from .positions import position_at
from .validation import validate


# ---------------------------------------------------------------------------
# Timing helpers
# ---------------------------------------------------------------------------
def travel_hours(distance: float, transport_speed: float) -> int:
    """Whole hours needed to move a part ``distance`` at ``transport_speed``."""
    if distance <= 0:
        return 0
    return int(math.ceil(distance / transport_speed))


def distance_between(a: Site, b: Site) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


@dataclass(frozen=True, order=True)
class AvailabilityInterval:
    """Span ``[start, end)`` during which a part is stationed at ``site_id``.

    ``end`` is ``None`` when the span runs to the end of the part's certified
    life.  Transit gaps appear in no interval.
    """

    site_id: str
    start: int
    end: int | None


def availability_intervals(
    part: Part, receipts: tuple[TransferReceipt, ...]
) -> tuple[AvailabilityInterval, ...]:
    """Split a part's timeline into spans where it is stationed at one site.

    The result is clipped to ``[commissioned_at, expires_at)`` and sorted.
    """
    raw: list[AvailabilityInterval] = []
    current_site = part.home_site
    current_start: int | None = None

    for receipt in receipts:
        raw.append(
            AvailabilityInterval(
                site_id=current_site, start=current_start, end=receipt.departed_at
            )
        )
        current_site = receipt.destination
        current_start = receipt.effective_at
    raw.append(AvailabilityInterval(site_id=current_site, start=current_start, end=None))

    clipped: list[AvailabilityInterval] = []
    for span in raw:
        start = (
            part.commissioned_at
            if span.start is None
            else max(span.start, part.commissioned_at)
        )
        end = part.expires_at() if span.end is None else min(span.end, part.expires_at())
        if end <= start:
            continue
        clipped.append(AvailabilityInterval(span.site_id, start, end))
    return tuple(sorted(clipped))


# ---------------------------------------------------------------------------
# Candidate routes
# ---------------------------------------------------------------------------
@dataclass(frozen=True, order=True)
class _Route:
    """One legal way to make ``part`` ready at one area.

    ``boarded_at`` is when the part can start moving (it is stationed at
    ``supplier`` and certified); ``ready_at`` is when it can be ready at the
    area.  For a part already stationed at the area both are its arrival.
    ``hold_until`` is the latest instant the route is valid, from the supplier
    span; it is always ``>= window.end`` for accepted routes.
    """

    supplier: str
    boarded_at: int
    ready_at: int
    lead_time: int
    distance: float
    via_borrow: bool
    hold_until: int


@dataclass(frozen=True)
class _Evaluation:
    routes: tuple[_Route, ...]
    failed: bool
    reason: str | None
    detail: str


_FAILURE_RANK = {
    results.REASON_EXPIRES_BEFORE_WINDOW_END: 0,
    results.REASON_LEAVES_BEFORE_WINDOW_END: 1,
    results.REASON_OUT_OF_RADIUS: 2,
    results.REASON_NO_BORROW_LINK: 3,
    results.REASON_NO_QUALIFICATION: 4,
    results.REASON_NOT_READY_IN_TIME: 5,
    results.REASON_NO_SUPPLY_SITE: 6,
}


def _evaluate_part_for_area(
    scenario: Scenario,
    part: Part,
    area: ServiceArea,
    window: ServiceWindow,
    site_map: dict[str, Site],
    qualification_map: dict,
    receipts: tuple[TransferReceipt, ...],
) -> _Evaluation:
    """Enumerate every legal route by which ``part`` can cover ``area``."""

    if part.expires_at() < window.end:
        return _Evaluation(
            routes=(),
            failed=True,
            reason=results.REASON_EXPIRES_BEFORE_WINDOW_END,
            detail=(
                f"certification ends at {part.expires_at()}, before the window "
                f"ends at {window.end}"
            ),
        )

    intervals = availability_intervals(part, receipts)
    if not intervals:
        return _Evaluation(
            routes=(),
            failed=True,
            reason=results.REASON_NO_SUPPLY_SITE,
            detail="part is never stationed anywhere inside its certified life",
        )

    routes: list[_Route] = []
    failures: list[tuple[int, int, str, str]] = []
    fallback_notes: list[str] = []

    def fail(reason: str, text: str) -> None:
        failures.append((_FAILURE_RANK[reason], len(failures), reason, text))

    def fallback(text: str) -> None:
        fallback_notes.append(text)

    for span in intervals:
        supplier = site_map.get(span.site_id)
        if supplier is None:  # pragma: no cover - validation prevents this
            continue
        span_end = part.expires_at() if span.end is None else span.end

        if span_end <= window.start:
            # The part has already left this site before the window begins, so
            # this span says nothing about the window.  Keep it only as a
            # last-resort diagnostic.
            fallback(
                f"part leaves {span.site_id} at {span_end}, before the window "
                f"starts at {window.start}"
            )
            continue

        # The part must stay in place for the whole window.  A scheduled
        # transport during the window makes the "available here" claim false,
        # even if the part would be back later.
        if span_end < window.end:
            fail(
                results.REASON_LEAVES_BEFORE_WINDOW_END,
                f"part leaves {span.site_id} at {span_end}, before the window "
                f"ends at {window.end}",
            )
            continue

        if span.site_id == area.site_id:
            if span.start >= window.end:
                fail(
                    results.REASON_NOT_READY_IN_TIME,
                    f"part only reaches {span.site_id} at {span.start}, after the "
                    f"window ends at {window.end}",
                )
                continue
            routes.append(
                _Route(
                    supplier=span.site_id,
                    boarded_at=span.start,
                    ready_at=span.start,
                    lead_time=0,
                    distance=0.0,
                    via_borrow=False,
                    hold_until=span_end,
                )
            )
            continue

        target = site_map.get(area.site_id)
        if target is None:  # pragma: no cover - validation prevents this
            continue

        distance = distance_between(supplier, target)
        if distance > area.support_radius:
            fail(
                results.REASON_OUT_OF_RADIUS,
                f"site {span.site_id} is {distance:.3f} away, beyond the "
                f"support radius {area.support_radius}",
            )
            continue

        link = _find_borrow_link(scenario, span.site_id, area.site_id)
        if link is None:
            fail(
                results.REASON_NO_BORROW_LINK,
                f"no permitted borrow relation from {span.site_id} to "
                f"{area.site_id}",
            )
            continue

        qualification = qualification_map.get((span.site_id, part.part_class))
        if qualification is None:
            fail(
                results.REASON_NO_QUALIFICATION,
                f"site {span.site_id} may not inspect {part.part_class!r} parts",
            )
            continue

        lead = (
            travel_hours(distance, scenario.transport_speed)
            + area.preparation_lead
            + qualification.inspection_hours
        )
        if link.max_lead_time is not None and lead > link.max_lead_time:
            fail(
                results.REASON_NOT_READY_IN_TIME,
                f"lead time {lead}h from {span.site_id} exceeds the borrow cap "
                f"{link.max_lead_time}h",
            )
            continue

        ready_at = span.start + lead
        if ready_at >= part.expires_at():
            fail(
                results.REASON_NOT_READY_IN_TIME,
                f"delivery from {span.site_id} at {ready_at} is after the part "
                f"expires at {part.expires_at()}",
            )
            continue
        if ready_at >= window.end:
            fail(
                results.REASON_NOT_READY_IN_TIME,
                f"delivery from {span.site_id} at {ready_at} is after the window "
                f"ends at {window.end}",
            )
            continue

        routes.append(
            _Route(
                supplier=span.site_id,
                boarded_at=span.start,
                ready_at=ready_at,
                lead_time=lead,
                distance=distance,
                via_borrow=True,
                hold_until=span_end,
            )
        )

    if routes:
        return _Evaluation(
            routes=tuple(sorted(set(routes))),
            failed=False,
            reason=None,
            detail=_describe_route(min(routes, key=lambda r: (r.ready_at, r.supplier))),
        )

    if failures:
        failures.sort(key=lambda item: (item[0], item[1]))
        reason, detail = failures[0][2], failures[0][3]
        detail = "; ".join(
            dict.fromkeys(
                text for rank, _, failed_reason, text in failures
                if failed_reason == reason
            )
        )
    elif fallback_notes:
        reason = results.REASON_NO_SUPPLY_SITE
        detail = "; ".join(dict.fromkeys(fallback_notes))
    else:
        reason = results.REASON_NO_SUPPLY_SITE
        detail = "no legal supply route"
    return _Evaluation(routes=(), failed=True, reason=reason, detail=detail)


def _describe_route(route: _Route) -> str:
    if not route.via_borrow:
        return f"stationed at {route.supplier}, ready from {route.ready_at}"
    return (
        f"borrowed from {route.supplier} at distance {route.distance:.3f}, "
        f"lead {route.lead_time}h, ready at {route.ready_at}"
    )


def _find_borrow_link(scenario: Scenario, lender: str, borrower: str):
    for link in scenario.borrow_links:
        if link.permits(lender, borrower):
            return link
    return None


def _route_admissible(route: _Route, moment: int, window_end: int) -> bool:
    """Whether this route lets the part cover an area tested at ``moment``."""
    return (
        route.ready_at <= moment
        and route.hold_until >= window_end
        and route.boarded_at <= moment
    )


# ---------------------------------------------------------------------------
# Bipartite matching
# ---------------------------------------------------------------------------
def _max_matching(
    positions: list[tuple[str, int]],
    edges: dict[tuple[str, int], list[str]],
) -> dict[tuple[str, int], str]:
    """Maximum bipartite matching via augmenting paths.

    ``edges`` maps each position to admissible part ids in a fixed sorted
    order, so the resulting matching is deterministic.
    """
    part_owner: dict[str, tuple[str, int]] = {}

    def augment(position: tuple[str, int], visited: set[str]) -> bool:
        for part_id in edges.get(position, ()):
            if part_id in visited:
                continue
            visited.add(part_id)
            holder = part_owner.get(part_id)
            if holder is None or augment(holder, visited):
                part_owner[part_id] = position
                return True
        return False

    for position in positions:
        augment(position, set())

    return {position: part_id for part_id, position in part_owner.items()}


# ---------------------------------------------------------------------------
# Window evaluation
# ---------------------------------------------------------------------------
def _evaluate_window(scenario: Scenario, window: ServiceWindow) -> results.WindowReport:
    site_map = scenario.site_map()
    area_map = scenario.area_map()
    qualification_map = scenario.qualification_map()

    areas: list[ServiceArea] = []
    for area_id in window.area_ids:
        area = area_map.get(area_id)
        if area is None:
            raise ScenarioError(
                f"window {window.window_id!r} references unknown area {area_id!r}"
            )
        areas.append(area)

    positions: list[tuple[str, int]] = []
    position_area: dict[tuple[str, int], ServiceArea] = {}
    for area in areas:
        for index in range(area.required_parts):
            key = (area.area_id, index)
            positions.append(key)
            position_area[key] = area

    parts = sorted(scenario.parts, key=lambda p: p.part_id)

    evaluation: dict[tuple[str, str], _Evaluation] = {}
    for part in parts:
        receipts = scenario.receipts_for(part.part_id)
        for area in areas:
            evaluation[(part.part_id, area.area_id)] = _evaluate_part_for_area(
                scenario, part, area, window, site_map, qualification_map, receipts
            )

    def edges_at(moment: int) -> dict[tuple[str, int], list[str]]:
        edges: dict[tuple[str, int], list[str]] = {}
        for position in positions:
            area = position_area[position]
            edges[position] = [
                part.part_id
                for part in parts
                if any(
                    _route_admissible(route, moment, window.end)
                    for route in evaluation[(part.part_id, area.area_id)].routes
                )
            ]
        return edges

    matching_now = _max_matching(positions, edges_at(window.start))

    # Earliest instant that allows a complete matching.  The matching can only
    # change where some route's ready time is crossed, so those are the only
    # instants worth testing.
    if len(matching_now) == len(positions):
        earliest_recoverable: int | None = window.start
    else:
        candidate_times = sorted(
            {
                route.ready_at
                for part in parts
                for area in areas
                for route in evaluation[(part.part_id, area.area_id)].routes
                if window.start < route.ready_at < window.end
            }
        )
        earliest_recoverable = None
        for moment in candidate_times:
            if len(_max_matching(positions, edges_at(moment))) == len(positions):
                earliest_recoverable = moment
                break

    assigned_by_area: dict[str, list[results.AssignedPart]] = {
        area.area_id: [] for area in areas
    }
    part_used_by: dict[str, set[str]] = {}
    for position in positions:
        part_id = matching_now.get(position)
        if part_id is None:
            continue
        area = position_area[position]
        route = _best_route(evaluation[(part_id, area.area_id)].routes, window)
        assert route is not None
        assigned_by_area[area.area_id].append(
            results.AssignedPart(
                part_id=part_id,
                supplier=route.supplier,
                lead_time=route.lead_time,
                ready_at=route.ready_at,
                via_borrow=route.via_borrow,
                area_id=area.area_id,
            )
        )
        part_used_by.setdefault(part_id, set()).add(area.area_id)

    area_reports: list[results.AreaCoverage] = []
    for area in areas:
        assigned = tuple(sorted(assigned_by_area[area.area_id]))
        covered = len(assigned)
        missing = tuple(
            index
            for index in range(area.required_parts)
            if (area.area_id, index) not in matching_now
        )

        excluded: list[results.Exclusion] = []
        assigned_ids = {a.part_id for a in assigned}
        for part in parts:
            if part.part_id in assigned_ids:
                continue
            entry = evaluation[(part.part_id, area.area_id)]
            if entry.failed:
                excluded.append(
                    results.Exclusion(
                        part_id=part.part_id,
                        reason=entry.reason or results.REASON_NO_SUPPLY_SITE,
                        detail=entry.detail,
                        earliest_ready=None,
                    )
                )
                continue
            if covered >= area.required_parts:
                # Area satisfied; unused legal parts are not worth reporting.
                continue
            earliest = min(route.ready_at for route in entry.routes)
            if earliest > window.start:
                excluded.append(
                    results.Exclusion(
                        part_id=part.part_id,
                        reason=results.REASON_NOT_READY_IN_TIME,
                        detail=(
                            f"earliest ready at {earliest}, after the window "
                            f"starts at {window.start}"
                        ),
                        earliest_ready=earliest,
                    )
                )
                continue
            other = sorted(part_used_by.get(part.part_id, set()) - {area.area_id})
            excluded.append(
                results.Exclusion(
                    part_id=part.part_id,
                    reason=results.REASON_ALLOCATED_ELSEWHERE,
                    detail=(
                        "used for area " + ", ".join(other) + " in this window"
                        if other
                        else "committed to another required position"
                    ),
                    earliest_ready=earliest,
                )
            )

        area_reports.append(
            results.AreaCoverage(
                area_id=area.area_id,
                required=area.required_parts,
                covered=covered,
                shortfall=area.required_parts - covered,
                missing_positions=missing,
                assigned=assigned,
                excluded=tuple(sorted(excluded)),
                earliest_recoverable_at=_area_recovery_time(
                    evaluation, parts, area, window
                ),
            )
        )

    total_required = sum(area.required_parts for area in areas)
    total_covered = sum(report.covered for report in area_reports)
    return results.WindowReport(
        window_id=window.window_id,
        start=window.start,
        end=window.end,
        covered=total_covered == total_required,
        total_required=total_required,
        total_covered=total_covered,
        earliest_recoverable_at=earliest_recoverable,
        areas=tuple(area_reports),
    )


def _best_route(routes: tuple[_Route, ...], window: ServiceWindow) -> _Route | None:
    admissible = [r for r in routes if _route_admissible(r, window.start, window.end)]
    if not admissible:
        return None
    return min(admissible, key=lambda r: (r.ready_at, r.supplier))


def _area_recovery_time(
    evaluation: dict[tuple[str, str], _Evaluation],
    parts: list[Part],
    area: ServiceArea,
    window: ServiceWindow,
) -> int | None:
    """Earliest instant this area alone could reach its required count.

    Cross-area competition is ignored here; the window-level value is the
    authoritative one.  This per-area value explains which area is the
    bottleneck.
    """
    if area.required_parts == 0:
        return window.start

    candidates = sorted(
        {
            max(route.ready_at, window.start)
            for part in parts
            for route in evaluation[(part.part_id, area.area_id)].routes
            if route.ready_at < window.end
        }
    )
    for moment in candidates:
        admissible = {
            part.part_id
            for part in parts
            if any(
                _route_admissible(route, moment, window.end)
                for route in evaluation[(part.part_id, area.area_id)].routes
            )
        }
        if len(admissible) >= area.required_parts:
            return moment
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def verify(
    scenario: Scenario, *, run_validation: bool = True
) -> results.VerificationReport:
    """Verify every window of ``scenario`` and return a structured report."""
    if run_validation:
        validate(scenario)

    window_reports = tuple(
        _evaluate_window(scenario, window) for window in scenario.windows
    )
    notes: list[str] = []
    area_map = scenario.area_map()
    for window in scenario.windows:
        for area_id in window.area_ids:
            if area_map[area_id].required_parts == 0:
                notes.append(
                    f"area {area_id} in window {window.window_id} requires no parts"
                )
    return results.VerificationReport(windows=window_reports, notes=tuple(notes))


def independent_coverage(
    scenario: Scenario, window: ServiceWindow, area_id: str
) -> int:
    """How many parts this area could count if it ignored every other area.

    This is the trap the module guards against: every area can look fully
    covered on its own while the joint ledger cannot satisfy both.  The value
    is capped at the area's ``required_parts``.
    """
    area = scenario.area_map()[area_id]
    site_map = scenario.site_map()
    qualification_map = scenario.qualification_map()

    count = 0
    for part in scenario.parts:
        entry = _evaluate_part_for_area(
            scenario,
            part,
            area,
            window,
            site_map,
            qualification_map,
            scenario.receipts_for(part.part_id),
        )
        if any(_route_admissible(r, window.start, window.end) for r in entry.routes):
            count += 1
    return min(count, area.required_parts)


def parts_on_hand_at(scenario: Scenario, moment: int) -> dict[str, list[str]]:
    """Return ``site -> sorted part ids`` immediately available at ``moment``.

    In-transit parts are absent everywhere, even if a ledger claims otherwise.
    """
    on_hand: dict[str, list[str]] = {site.site_id: [] for site in scenario.sites}
    for part in scenario.parts:
        if not part.is_usable_at(moment):
            continue
        position = position_at(part, scenario.receipts_for(part.part_id), moment)
        for site_id in position.immediately_available_at:
            on_hand[site_id].append(part.part_id)
    return {site_id: sorted(ids) for site_id, ids in on_hand.items()}


def ledger_claims_at(scenario: Scenario, moment: int) -> dict[str, list[dict]]:
    """Return what each regional ledger *claims* at ``moment``.

    This exposes the mismatch the module exists to guard against: a part in
    transit can show up in two ledgers with different hand-over states.  Each
    entry is ``{"part_id", "state", "owner"}`` with state one of ``"owned"``,
    ``"sent"`` or ``"received"``.  Use :func:`parts_on_hand_at` for actual
    availability.
    """
    claims: dict[str, list[dict]] = {site.site_id: [] for site in scenario.sites}
    for part in scenario.parts:
        if not part.is_usable_at(moment):
            continue
        receipts = scenario.receipts_for(part.part_id)
        position = position_at(part, receipts, moment)
        if position.state == "in_transit":
            claims[position.owner].append(
                {"part_id": part.part_id, "state": "sent", "owner": position.owner}
            )
            active = next(
                r for r in receipts if r.receipt_id == position.active_receipt_id
            )
            if active.destination_claims_receipt_at(moment):
                claims[active.destination].append(
                    {
                        "part_id": part.part_id,
                        "state": "received",
                        "owner": position.owner,
                    }
                )
        elif position.location is not None:
            claims[position.location].append(
                {"part_id": part.part_id, "state": "owned", "owner": position.owner}
            )
    for site_id in claims:
        claims[site_id].sort(key=lambda item: (item["part_id"], item["state"]))
    return claims
