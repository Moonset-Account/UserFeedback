"""Condition domains and scenario (branch assignment) enumeration."""

from __future__ import annotations

from itertools import product
from typing import Iterator

from .model import Edge, EventGraph


def condition_domains(graph: EventGraph) -> dict[str, tuple[str, ...]]:
    """Collect, for every condition id, the branches appearing on edges.

    Branch order is first-seen order, so scenario enumeration is deterministic.
    """
    domains: dict[str, list[str]] = {}
    for edge in graph.edges:
        if edge.labeled:
            assert edge.condition is not None and edge.branch is not None
            bucket = domains.setdefault(edge.condition, [])
            if edge.branch not in bucket:
                bucket.append(edge.branch)
    return {name: tuple(values) for name, values in domains.items()}


def iter_scenarios(
    domains: dict[str, tuple[str, ...]],
) -> Iterator[dict[str, str]]:
    """Yield every full assignment of condition id -> branch."""
    if not domains:
        yield {}
        return
    names = list(domains)
    for combo in product(*(domains[name] for name in names)):
        yield dict(zip(names, combo))


def edge_active(edge: Edge, assignment: dict[str, str]) -> bool:
    """Whether an edge is reachable under a branch assignment."""
    if not edge.labeled:
        return True
    return assignment.get(edge.condition) == edge.branch
