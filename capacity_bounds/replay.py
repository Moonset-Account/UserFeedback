"""Deterministic replay of request allocation inside one scenario.

Requests are processed by descending priority (ties keep input order, the
sort is stable).  Each request tries the scenario's routes in preference
order and is placed on the first route whose backend still has enough
remaining capacity.  Placement is all-or-nothing: a request is never split.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .models import Request, Scenario


@dataclass(frozen=True)
class ScenarioReplay:
    """Outcome of replaying one scenario."""

    scenario: str
    failed_domains: frozenset
    served_volume: Fraction
    total_demand: Fraction
    success_ratio: Fraction | None  # None iff total_demand == 0
    placements: tuple  # tuple[(request_name, route_name), ...] in service order
    unserved_requests: tuple


def replay(scenario: Scenario, requests) -> ScenarioReplay:
    """Replay ``requests`` against ``scenario`` and count served volume."""
    requests = list(requests)
    for req in requests:
        if not isinstance(req, Request):
            raise TypeError("requests must be Request instances")
    total = sum((req.demand for req in requests), Fraction(0))
    remaining = dict(scenario.capacities)
    ordered = sorted(requests, key=lambda r: r.priority, reverse=True)
    placements = []
    unserved = []
    served_volume = Fraction(0)
    for req in ordered:
        chosen = None
        for route in scenario.routes:
            if remaining[route.backend] >= req.demand:
                remaining[route.backend] -= req.demand
                chosen = route.name
                break
        if chosen is None:
            unserved.append(req.name)
        else:
            placements.append((req.name, chosen))
            served_volume += req.demand
    return ScenarioReplay(
        scenario=scenario.name,
        failed_domains=scenario.failed_domains,
        served_volume=served_volume,
        total_demand=total,
        success_ratio=(served_volume / total) if total > 0 else None,
        placements=tuple(placements),
        unserved_requests=tuple(unserved),
    )
