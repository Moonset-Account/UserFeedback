"""Exhaustive constrained simplification solver.

The search enumerates **every** subsequence of the input ring whose vertex
count is within the budget (a ring is a cycle, so a subsequence is uniquely
identified by its increasing tuple of original vertex indices).  Each
candidate is validated with exact geometry against every publishing
constraint from the task statement.  The unique answer is the legal candidate
with the smallest extra covered area; ties are broken by the lexicographically
smallest retained vertex-index tuple (the "按顶点编号" rule).

The enumeration is deliberately exhaustive -- the task requires comparing
*all* legal simplifications rather than using a greedy/local straightening
rule, because straightening two notches that are each safe alone can jointly
cut a mandatory passage.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import combinations
from typing import Sequence

from .connectivity import check_passage, point_public
from .geometry import (
    abs_area2,
    interior_witness,
    is_simple_ring,
    polygon_contains_polygon,
    rings_properly_cross,
)
from .model import Candidate, Passage, PublishResult, Point, Ring


class NoLegalPublicationError(RuntimeError):
    """Raised when no candidate satisfies every hard constraint."""

    def __init__(self, message: str, rejected_counts: dict[str, int] | None = None):
        super().__init__(message)
        self.rejected_counts = rejected_counts or {}


def _coerce_ring(ring: Sequence[Sequence[int]], name: str) -> Ring:
    try:
        out = tuple((int(x), int(y)) for x, y in ring)  # type: ignore[misc]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a sequence of integer (x, y) points") from exc
    if len(out) < 3:
        raise ValueError(f"{name} must contain at least 3 vertices")
    if len(set(out)) != len(out):
        raise ValueError(f"{name} contains duplicate vertices")
    return out


def _coerce_passage(p: Passage | Sequence[Point]) -> Passage:
    if isinstance(p, Passage):
        return p
    return Passage(p)


def _candidate_contains_outer(
    ring: Ring, outer: Ring, outer_witness: object
) -> bool:
    """Fast containment test specialised to a subsequence candidate."""
    for q in outer:
        from .geometry import point_inside_or_on

        if not point_inside_or_on(q, ring):
            return False
    if rings_properly_cross(ring, outer):
        return False
    if outer_witness is not None:
        from .geometry import point_inside_or_on

        return point_inside_or_on(outer_witness, ring)
    return polygon_contains_polygon(ring, outer)


def enumerate_candidates(
    outer: Sequence[Sequence[int]],
    *,
    holes: Sequence[Sequence[Sequence[int]]] = (),
    passages: Sequence[Passage | Sequence[Point]] = (),
    observations: Sequence[Point] = (),
    max_vertices: int,
) -> list[Candidate]:
    """Enumerate and evaluate every budget-feasible subsequence.

    Returns candidates in enumeration order (increasing vertex count, then
    lexicographic index tuple).  Use :func:`publish_boundary` for the
    optimised unique answer.
    """
    outer_r = _coerce_ring(outer, "outer ring")
    n = len(outer_r)
    holes_r = tuple(_coerce_ring(h, "hole ring") for h in holes)
    passages_r = tuple(_coerce_passage(p) for p in passages)
    obs_r = tuple((int(x), int(y)) for x, y in observations)  # type: ignore[misc]

    budget = int(max_vertices)
    if budget < 3:
        raise ValueError("max_vertices (vertex budget) must be at least 3")
    upper = min(budget, n)

    # Input sanity checks: holes are inner rings of the forbidden zone.
    if not is_simple_ring(outer_r):
        raise ValueError("outer ring is not a simple closed ring")
    outer_witness = interior_witness(outer_r)
    for h in holes_r:
        if not is_simple_ring(h):
            raise ValueError("a hole ring is not simple")
        if not polygon_contains_polygon(outer_r, h):
            raise ValueError("a hole ring must lie inside the outer ring")
    for i in range(len(holes_r)):
        for j in range(i + 1, len(holes_r)):
            if rings_properly_cross(holes_r[i], holes_r[j]):
                raise ValueError("hole rings must not cross each other")

    outer_area2 = abs_area2(outer_r)
    candidates: list[Candidate] = []

    for k in range(3, upper + 1):
        for indices in combinations(range(n), k):
            ring = tuple(outer_r[i] for i in indices)
            reasons: list[str] = []
            reports = ()

            if not is_simple_ring(ring):
                reasons.append("non_simple_ring")
            elif not _candidate_contains_outer(ring, outer_r, outer_witness):
                reasons.append("confidential_not_contained")
            else:
                # Holes must remain proper holes inside the published outer.
                hole_ok = True
                for h in holes_r:
                    if not polygon_contains_polygon(ring, h):
                        hole_ok = False
                        break
                if not hole_ok:
                    reasons.append("hole_not_retained")
                else:
                    # Authorised observation points must stay public.
                    if any(not point_public(o, ring, holes_r) for o in obs_r):
                        reasons.append("observation_swallowed")
                    else:
                        reports = tuple(
                            check_passage(p, ring, holes_r) for p in passages_r
                        )
                        if any(not r.ok for r in reports):
                            reasons.append("passage_connectivity")

            extra2 = abs_area2(ring) - outer_area2
            candidates.append(
                Candidate(
                    indices=tuple(indices),
                    ring=ring,
                    extra_area2=extra2,
                    legal=not reasons,
                    rejection_reasons=tuple(reasons),
                    passage_reports=reports,
                )
            )
    return candidates


def publish_boundary(
    outer: Sequence[Sequence[int]],
    *,
    holes: Sequence[Sequence[Sequence[int]]] = (),
    passages: Sequence[Passage | Sequence[Point]] = (),
    observations: Sequence[Point] = (),
    max_vertices: int,
) -> PublishResult:
    """Find the unique optimal legal published ring.

    Parameters
    ----------
    outer:
        Closed integer-coordinate ring of the confidential/forbidden zone
        (the detailed survey boundary).  The first vertex is the ring's
        number-0 vertex; cyclic order is preserved.
    holes:
        Inner closed rings of the forbidden zone (public enclaves that must
        remain holes in the published fence).
    passages:
        Mandatory public passages as :class:`Passage` objects or point
        sequences (ordered polylines; first/last points are the two ends).
    observations:
        Authorised public observation points that must remain outside the
        fenced solid (or inside a retained hole).
    max_vertices:
        Hard upper bound on the number of vertices of the output outer ring.

    Returns
    -------
    PublishResult
        The chosen ring, its retained original indices, exact extra area,
        every evaluated candidate and a rejection histogram.

    Raises
    ------
    NoLegalPublicationError
        If no budget-feasible subsequence satisfies all constraints.
    ValueError
        If the input rings are malformed.
    """
    outer_r = _coerce_ring(outer, "outer ring")
    holes_r = tuple(_coerce_ring(h, "hole ring") for h in holes)
    passages_r = tuple(_coerce_passage(p) for p in passages)
    obs_r = tuple((int(x), int(y)) for x, y in observations)  # type: ignore[misc]
    budget = int(max_vertices)
    if budget < 3:
        raise ValueError("max_vertices (vertex budget) must be at least 3")

    candidates = enumerate_candidates(
        outer_r,
        holes=holes_r,
        passages=passages_r,
        observations=obs_r,
        max_vertices=budget,
    )

    rejected_counts: dict[str, int] = {}
    legal: list[Candidate] = []
    for c in candidates:
        if c.legal:
            legal.append(c)
        else:
            for reason in c.rejection_reasons:
                rejected_counts[reason] = rejected_counts.get(reason, 0) + 1

    if not legal:
        raise NoLegalPublicationError(
            "no legal simplification exists under the given budget and constraints",
            rejected_counts,
        )

    best = min(legal, key=lambda c: (c.extra_area2, c.indices))

    best_reports = tuple(
        check_passage(p, best.ring, holes_r) for p in passages_r
    )
    extra_area = Fraction(best.extra_area2, 2)

    notes: list[str] = []
    if budget > len(outer_r):
        notes.append(
            f"budget {budget} exceeds the {len(outer_r)} input vertices; "
            "the full original ring was eligible"
        )
    # Detect an exact area tie resolved by the index rule.
    tied = [c for c in legal if c.extra_area2 == best.extra_area2]
    if len(tied) > 1:
        notes.append(
            "equal extra-area candidates were resolved by the lexicographic "
            f"vertex-index rule; {len(tied)} candidates shared the minimum area"
        )

    return PublishResult(
        outer=best.ring,
        outer_indices=best.indices,
        holes=holes_r,
        passages=passages_r,
        observations=obs_r,
        max_vertices=budget,
        original_outer=outer_r,
        extra_area2=best.extra_area2,
        extra_area=extra_area,
        candidates_evaluated=len(candidates),
        legal_candidates=tuple(sorted(legal, key=lambda c: (c.extra_area2, c.indices))),
        rejected_counts=rejected_counts,
        passage_reports=best_reports,
        tie_break_key=best.indices,
        notes=tuple(notes),
    )
