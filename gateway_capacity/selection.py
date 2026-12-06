"""Candidate capacity selection: cheapest configuration meeting all targets."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, Mapping, Optional, Sequence, Tuple, Union

from .model import Capacity, Headroom, Number, RequestClass, as_fraction
from .solver import Evaluation, evaluate_capacity


@dataclass(frozen=True)
class CandidateResult:
    """Evaluation of one candidate plus its feasibility verdict."""

    capacity: Capacity
    evaluation: Evaluation
    feasible: bool
    violations: Mapping[str, Fraction]  # class -> blocking minus target (> 0)


@dataclass(frozen=True)
class Selection:
    """Outcome of a selection run.

    ``results`` keeps one entry per candidate in input order; ``chosen`` is
    the cheapest feasible candidate, or ``None`` when no candidate meets
    every per-class target.
    """

    results: Tuple[CandidateResult, ...]
    chosen: Optional[CandidateResult]


def select_configuration(
    classes: Sequence[RequestClass],
    candidates: Sequence[Capacity],
    targets: Mapping[str, Number],
    headroom: Headroom | None = None,
) -> Selection:
    """Pick the lowest-cost capacity satisfying every per-class target.

    ``targets`` maps each class name to the maximum tolerable blocking
    probability (exact rational).  Ties on cost are broken deterministically
    by (connections, slots, label).
    """
    classes = tuple(classes)
    headroom = headroom if headroom is not None else Headroom(0, 0)
    names = {c.name for c in classes}
    if len(names) != len(classes):
        raise ValueError("class names must be unique")
    normalised: Dict[str, Fraction] = {}
    for name, limit in targets.items():
        if name not in names:
            raise ValueError(f"target given for unknown class {name!r}")
        limit = as_fraction(limit)
        if not 0 <= limit <= 1:
            raise ValueError(f"target for {name!r} must be in [0, 1]")
        normalised[name] = limit
    missing = names - set(normalised)
    if missing:
        raise ValueError(f"missing blocking targets for classes: {sorted(missing)}")

    results = []
    for capacity in candidates:
        evaluation = evaluate_capacity(classes, capacity, headroom)
        violations = {
            name: evaluation.blocking[name] - limit
            for name, limit in normalised.items()
            if evaluation.blocking[name] > limit
        }
        results.append(
            CandidateResult(
                capacity=capacity,
                evaluation=evaluation,
                feasible=not violations,
                violations=violations,
            )
        )

    feasible = [r for r in results if r.feasible]
    chosen = min(
        feasible,
        key=lambda r: (
            r.capacity.cost,
            r.capacity.connections,
            r.capacity.slots,
            r.capacity.label,
        ),
        default=None,
    )
    return Selection(results=tuple(results), chosen=chosen)
