"""Automatic per-ticket re-check (自动回查).

For every ticket class the verifier independently computes:

* the authoritative shortest times on the **original** network with the
  expanded line-state router (:class:`~routepublish.oracle.OriginalNetwork`);
* the shortest times on the **published** connection graph with the
  line-label transfer router (:class:`~routepublish.public.PublishedMap`);

for every public source/target pair, both for fresh starts and for seeded
"continue after arriving on line ``L``" states.  Any disagreement is recorded
as a :class:`Mismatch` instead of being raised silently.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .contraction import PublicConnection
from .model import RouteNetwork
from .oracle import OriginalNetwork
from .public import PublishedMap


@dataclass(frozen=True)
class Mismatch:
    ticket_class: str
    source: str
    target: str
    oracle_minutes: Optional[float]
    published_minutes: Optional[float]
    initial_line: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "ticket_class": self.ticket_class,
            "source": self.source,
            "target": self.target,
            "initial_line": self.initial_line,
            "oracle_minutes": _num(self.oracle_minutes),
            "published_minutes": _num(self.published_minutes),
        }


@dataclass
class TicketCheck:
    ticket_class: str
    comparisons: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)
    seeded: bool = True

    @property
    def matched(self) -> bool:
        return not self.mismatches

    def to_dict(self) -> dict:
        return {
            "ticket_class": self.ticket_class,
            "comparisons": self.comparisons,
            "matched": self.matched,
            "mismatches": [m.to_dict() for m in self.mismatches],
        }


@dataclass
class VerificationReport:
    ticket_checks: list[TicketCheck] = field(default_factory=list)
    seeded_checks: bool = True

    @property
    def all_passed(self) -> bool:
        return all(check.matched for check in self.ticket_checks)

    @property
    def total_comparisons(self) -> int:
        return sum(c.comparisons for c in self.ticket_checks)

    def mismatches(self) -> list[Mismatch]:
        return [m for c in self.ticket_checks for m in c.mismatches]

    def raise_if_failed(self) -> None:
        if not self.all_passed:
            from .errors import VerificationError

            raise VerificationError(self)

    def to_dict(self) -> dict:
        return {
            "all_passed": self.all_passed,
            "seeded_checks": self.seeded_checks,
            "total_comparisons": self.total_comparisons,
            "tickets": [c.to_dict() for c in self.ticket_checks],
        }


def _same(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if a == b:
        return True
    return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)


def _num(value: Optional[float]):
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def verify_equivalence(
    network: RouteNetwork,
    connections: list[PublicConnection],
    *,
    ticket_classes: Optional[list[str]] = None,
    include_seeded: bool = True,
) -> VerificationReport:
    """Compare original vs published shortest times for every ticket class."""
    oracle = OriginalNetwork(network)
    published = PublishedMap(network, connections)
    tickets = list(ticket_classes or network.ticket_classes)
    public_ids = [stop.id for stop in network.public_stops()]
    report = VerificationReport(seeded_checks=include_seeded)

    seed_lines: list[Optional[str]] = [None]
    if include_seeded:
        seed_lines.extend(sorted(network.lines))

    for ticket in tickets:
        check = TicketCheck(ticket_class=ticket, seeded=include_seeded)
        for initial_line in seed_lines:
            oracle_times = oracle.all_public_times(ticket, initial_line)
            public_times = published.all_public_times(ticket, initial_line)
            for source in public_ids:
                for target in public_ids:
                    check.comparisons += 1
                    o = oracle_times[source][target]
                    p = public_times[source][target]
                    if not _same(o, p):
                        check.mismatches.append(
                            Mismatch(
                                ticket_class=ticket,
                                source=source,
                                target=target,
                                oracle_minutes=o,
                                published_minutes=p,
                                initial_line=initial_line,
                            )
                        )
        report.ticket_checks.append(check)
    return report
