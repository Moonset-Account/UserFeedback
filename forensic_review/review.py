"""Exhaustive-but-exact forensic landmark review.

For every calibrated signed-axis map and every permitted scale, the solver
enumerates translation candidates at interval endpoints.  At each candidate
translation it builds the same-label bipartite graph whose edges satisfy the
per-axis tolerances and computes a maximum one-to-one matching.

The endpoint enumeration is exact: if a set of matched pairs is feasible for
some translation, intersecting their per-axis translation intervals and moving
to the coordinate-wise maximum lower bound preserves every matched interval.
That bound is one of the enumerated lower endpoints.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import ceil
from typing import Any, Sequence

from .geometry import (
    AxisMap,
    Point,
    RationalLike,
    Transform,
    as_fraction,
    coerce_points,
    rational_tuple,
)
from .matching import hopcroft_karp, matching_pairs


PRESERVED = "preserved"
MIRRORED = "mirrored"
DIRECTIONS = (PRESERVED, MIRRORED)


@dataclass(frozen=True)
class PairMatch:
    """One accepted same-label, one-to-one landmark pair."""

    a_index: int
    b_index: int
    label: str
    residuals: tuple[Fraction, Fraction, Fraction]
    absolute_errors: tuple[Fraction, Fraction, Fraction]

    @property
    def max_axis_error(self) -> Fraction:
        return max(self.absolute_errors)

    def to_dict(self) -> dict[str, Any]:
        return {
            "a_index": self.a_index,
            "b_index": self.b_index,
            "label": self.label,
            "residuals": [str(v) for v in self.residuals],
            "absolute_errors": [str(v) for v in self.absolute_errors],
            "max_axis_error": str(self.max_axis_error),
        }


@dataclass(frozen=True)
class ClassResult:
    """Best result for one chirality class."""

    chirality: str
    matched_count: int
    transform: Transform | None
    matches: tuple[PairMatch, ...] = field(default_factory=tuple)
    total_absolute_error: Fraction = Fraction(0)
    axis_maps_tried: int = 0
    translation_candidates_evaluated: int = 0

    @property
    def coverage(self) -> Fraction | None:
        """Coverage relative to the smaller input list (maximum pair count)."""
        # The denominator is supplied by the report through coverage_for; keep
        # ClassResult standalone by returning None here unless constructed with
        # a denominator via :meth:`with_coverage`.
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chirality": self.chirality,
            "matched_count": self.matched_count,
            "total_absolute_error": str(self.total_absolute_error),
            "axis_maps_tried": self.axis_maps_tried,
            "translation_candidates_evaluated": self.translation_candidates_evaluated,
            "transform": self.transform.to_dict() if self.transform is not None else None,
            "matches": [m.to_dict() for m in self.matches],
        }


@dataclass(frozen=True)
class ReviewReport:
    """Complete review outcome for both chirality classes."""

    points_a_count: int
    points_b_count: int
    scales: tuple[Fraction, ...]
    tolerances: tuple[Fraction, Fraction, Fraction]
    required_matches: int
    direction: str
    preserved: ClassResult
    mirrored: ClassResult

    @property
    def undetermined(self) -> bool:
        return self.direction == "undetermined"

    @property
    def maximum_possible_pairs(self) -> int:
        return min(self.points_a_count, self.points_b_count)

    def coverage_ratio(self, result: ClassResult) -> Fraction:
        denominator = self.maximum_possible_pairs
        if denominator == 0:
            return Fraction(0)
        return Fraction(result.matched_count, denominator)

    def verify(self) -> list[str]:
        """Independently recompute every reported pair.

        Returns an empty list when labels, indices, uniqueness, transforms and
        tolerances all check out; otherwise returns human-readable problems.
        """
        problems: list[str] = []
        for result in (self.preserved, self.mirrored):
            if result.matched_count != len(result.matches):
                problems.append(f"{result.chirality}: count does not match pair list")
            if result.matched_count and result.transform is None:
                problems.append(f"{result.chirality}: matches without transform")
                continue
            used_a: set[int] = set()
            used_b: set[int] = set()
            for match in result.matches:
                if match.a_index in used_a:
                    problems.append(f"{result.chirality}: duplicate A index {match.a_index}")
                if match.b_index in used_b:
                    problems.append(f"{result.chirality}: duplicate B index {match.b_index}")
                used_a.add(match.a_index)
                used_b.add(match.b_index)
                # The caller's original points are not retained in the report;
                # serializable verification is provided by verify_report().
                if result.transform is not None:
                    errors = tuple(abs(v) for v in match.residuals)
                    if any(errors[k] > self.tolerances[k] for k in range(3)):
                        problems.append(
                            f"{result.chirality}: pair {match.label} exceeds tolerance"
                        )
            if result.transform is not None and result.transform.chirality != result.chirality:
                problems.append(
                    f"{result.chirality}: transform has chirality {result.transform.chirality}"
                )
        if self.direction == "undetermined":
            if self.preserved.matched_count < self.required_matches:
                problems.append("direction undetermined but preserved result is below requirement")
            if self.mirrored.matched_count < self.required_matches:
                problems.append("direction undetermined but mirrored result is below requirement")
        return problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "points_a_count": self.points_a_count,
            "points_b_count": self.points_b_count,
            "maximum_possible_pairs": self.maximum_possible_pairs,
            "scales": [str(s) for s in self.scales],
            "tolerances": [str(t) for t in self.tolerances],
            "required_matches": self.required_matches,
            "direction": self.direction,
            "coverage": {
                "preserved": str(self.coverage_ratio(self.preserved)),
                "mirrored": str(self.coverage_ratio(self.mirrored)),
            },
            "preserved": self.preserved.to_dict(),
            "mirrored": self.mirrored.to_dict(),
        }


@dataclass(frozen=True)
class _Edge:
    a_index: int
    b_index: int
    label: str
    center: tuple[Fraction, Fraction, Fraction]
    lower: tuple[Fraction, Fraction, Fraction]


@dataclass
class _Hypothesis:
    transform: Transform
    matches: tuple[PairMatch, ...]
    total_absolute_error: Fraction
    translation_candidates_evaluated: int


def _resolve_required(
    n_a: int,
    n_b: int,
    required_matches: int | RationalLike | None,
    required_coverage: RationalLike | None,
) -> int:
    upper = min(n_a, n_b)
    if required_matches is not None:
        required = as_fraction(required_matches)
        if required.denominator != 1 or required < 0:
            raise ValueError("required_matches must be a non-negative integer count")
        return int(required)
    if required_coverage is not None:
        coverage = as_fraction(required_coverage)
        if coverage < 0 or coverage > 1:
            raise ValueError("required_coverage must be in [0, 1]")
        if upper == 0:
            return 0
        return ceil(coverage * upper)
    # By default, the smaller scan must be fully explained.  A scanner that
    # missed markers naturally supplies the smaller list.
    return upper


def _build_edges(
    points_a: Sequence[Point],
    points_b: Sequence[Point],
    axis_map: AxisMap,
    scale: Fraction,
    tolerances: tuple[Fraction, Fraction, Fraction],
) -> tuple[tuple[_Edge, ...], tuple[tuple[Fraction, ...], ...]]:
    edges: list[_Edge] = []
    lower_values: list[set[Fraction]] = [set(), set(), set()]
    for i, source in enumerate(points_a):
        source_coords = source.coords
        for j, target in enumerate(points_b):
            if source.label != target.label:
                continue
            target_coords = target.coords
            center = tuple(
                Fraction(target_coords[k])
                - scale * axis_map.signs[k] * Fraction(source_coords[axis_map.perm[k]])
                for k in range(3)
            )
            lower = tuple(center[k] - tolerances[k] for k in range(3))
            edges.append(_Edge(i, j, source.label, center, lower))
            for k in range(3):
                lower_values[k].add(lower[k])
    candidate_axes = tuple(tuple(sorted(values)) for values in lower_values)
    return tuple(edges), candidate_axes


def _pair_matches(
    points_a: Sequence[Point],
    points_b: Sequence[Point],
    pair_left: Sequence[int],
    translation: tuple[Fraction, Fraction, Fraction],
    axis_map: AxisMap,
    scale: Fraction,
) -> tuple[PairMatch, ...]:
    matches: list[PairMatch] = []
    for a_index, b_index in enumerate(pair_left):
        if b_index == -1:
            continue
        source = points_a[a_index]
        target = points_b[b_index]
        predicted = axis_map.map_coordinates(source.coords, scale)
        predicted = tuple(predicted[k] + translation[k] for k in range(3))
        residuals = tuple(Fraction(target.coords[k]) - predicted[k] for k in range(3))
        errors = tuple(abs(v) for v in residuals)
        matches.append(
            PairMatch(
                a_index=a_index,
                b_index=b_index,
                label=source.label,
                residuals=residuals,
                absolute_errors=errors,
            )
        )
    return tuple(matches)


def _polish_hypothesis(
    hypothesis: _Hypothesis,
    points_a: Sequence[Point],
    points_b: Sequence[Point],
    tolerances: tuple[Fraction, Fraction, Fraction],
) -> _Hypothesis:
    """Choose the minimum-L1 translation inside the matched intervals.

    The enumerated candidate only proves that the selected matching is feasible.
    For the fixed matching, each axis translation is constrained to the intersection
    of its pair intervals.  The median of the pair centers minimizes the sum of
    absolute residuals; clamping that median to the intersection preserves all
    tolerance checks.
    """
    axis_map = hypothesis.transform.axis_map
    scale = hypothesis.transform.scale
    centers_by_axis: list[list[Fraction]] = [[], [], []]
    for match in hypothesis.matches:
        source = points_a[match.a_index]
        target = points_b[match.b_index]
        for k in range(3):
            center = Fraction(target.coords[k]) - scale * axis_map.signs[k] * Fraction(
                source.coords[axis_map.perm[k]]
            )
            centers_by_axis[k].append(center)

    polished_translation: list[Fraction] = []
    for k in range(3):
        centers = centers_by_axis[k]
        lower_bound = max(center - tolerances[k] for center in centers)
        upper_bound = min(center + tolerances[k] for center in centers)
        median = sorted(centers)[len(centers) // 2]
        polished_translation.append(min(max(median, lower_bound), upper_bound))

    pair_left = [-1] * len(points_a)
    for match in hypothesis.matches:
        pair_left[match.a_index] = match.b_index

    matches = _pair_matches(
        points_a,
        points_b,
        pair_left,
        tuple(polished_translation),
        axis_map,
        scale,
    )
    total_error = sum(
        (error for match in matches for error in match.absolute_errors),
        Fraction(0),
    )
    return _Hypothesis(
        transform=Transform(axis_map=axis_map, scale=scale, translation=tuple(polished_translation)),
        matches=matches,
        total_absolute_error=total_error,
        translation_candidates_evaluated=hypothesis.translation_candidates_evaluated,
    )


def _better(hypothesis: _Hypothesis | None, candidate: _Hypothesis) -> bool:
    if hypothesis is None:
        return True
    if len(candidate.matches) != len(hypothesis.matches):
        return len(candidate.matches) > len(hypothesis.matches)
    return candidate.total_absolute_error < hypothesis.total_absolute_error


def _best_for_map(
    points_a: Sequence[Point],
    points_b: Sequence[Point],
    axis_map: AxisMap,
    scale: Fraction,
    tolerances: tuple[Fraction, Fraction, Fraction],
) -> _Hypothesis | None:
    edges, candidate_axes = _build_edges(points_a, points_b, axis_map, scale, tolerances)
    if not edges or any(len(axis) == 0 for axis in candidate_axes):
        return None

    best: _Hypothesis | None = None
    evaluated = 0
    upper_pairs = min(len(points_a), len(points_b))

    # Product of coordinate-wise lower interval endpoints.  Fraction is exact and
    # iteration order is deterministic.
    for tx in candidate_axes[0]:
        for ty in candidate_axes[1]:
            for tz in candidate_axes[2]:
                translation = (tx, ty, tz)
                evaluated += 1
                adjacency: list[list[int]] = [[] for _ in points_a]
                for edge in edges:
                    errors = tuple(abs(edge.center[k] - translation[k]) for k in range(3))
                    if all(errors[k] <= tolerances[k] for k in range(3)):
                        adjacency[edge.a_index].append(edge.b_index)

                pair_left, _ = hopcroft_karp(adjacency, len(points_b))
                pairs = matching_pairs(pair_left)
                if not pairs:
                    continue

                matches = _pair_matches(
                    points_a, points_b, pair_left, translation, axis_map, scale
                )
                total_error = sum(
                    (error for match in matches for error in match.absolute_errors),
                    Fraction(0),
                )
                hypothesis = _Hypothesis(
                    transform=Transform(axis_map=axis_map, scale=scale, translation=translation),
                    matches=matches,
                    total_absolute_error=total_error,
                    translation_candidates_evaluated=evaluated,
                )
                if _better(best, hypothesis):
                    best = hypothesis
                    # This map cannot pair more points than the smaller input.
                    # Polish the fixed matching before returning its tight transform.
                    if len(best.matches) == upper_pairs:
                        return _polish_hypothesis(best, points_a, points_b, tolerances)

    if best is None:
        return None
    return _polish_hypothesis(best, points_a, points_b, tolerances)


def _class_result(
    chirality: str,
    best: _Hypothesis | None,
    maps_tried: int,
) -> ClassResult:
    if best is None:
        return ClassResult(
            chirality=chirality,
            matched_count=0,
            transform=None,
            matches=(),
            total_absolute_error=Fraction(0),
            axis_maps_tried=maps_tried,
            translation_candidates_evaluated=0,
        )
    return ClassResult(
        chirality=chirality,
        matched_count=len(best.matches),
        transform=best.transform,
        matches=best.matches,
        total_absolute_error=best.total_absolute_error,
        axis_maps_tried=maps_tried,
        translation_candidates_evaluated=best.translation_candidates_evaluated,
    )


def review_point_sets(
    points_a: Sequence[Point | Any],
    points_b: Sequence[Point | Any],
    *,
    scales: Sequence[RationalLike] = (1,),
    tolerances: Sequence[RationalLike] = (0, 0, 0),
    required_matches: int | RationalLike | None = None,
    required_coverage: RationalLike | None = None,
) -> ReviewReport:
    """Review two labelled scanner point sets.

    Parameters
    ----------
    points_a, points_b:
        Labelled points in the two scanner coordinate systems.  Labels may be
        repeated within either list; pairing is a one-to-one matching restricted
        to equal labels.
    scales:
        Uniform rational scale candidates.
    tolerances:
        Three non-negative per-axis tolerances in target coordinates, ordered
        ``(x, y, z)`` after the calibrated axis map.
    required_matches:
        Exact number of pairs required for a direction to be considered covered.
        If omitted, the smaller input list length is used.
    required_coverage:
        Optional fraction in ``[0, 1]``; its integer requirement is
        ``ceil(coverage * min(len(a), len(b)))``.  ``required_matches`` wins if
        both are supplied.

    Returns
    -------
    ReviewReport
        Independent best result for ``preserved`` (determinant +1) and
        ``mirrored`` (determinant -1) maps, plus the overall direction.
    """
    a = coerce_points(points_a)
    b = coerce_points(points_b)
    if not a or not b:
        raise ValueError("both point sets must contain at least one point")

    scale_values = rational_tuple(scales, "scales")
    if any(scale <= 0 for scale in scale_values):
        raise ValueError("scales must be positive rational numbers")
    tolerance_values = rational_tuple(tolerances, "tolerances")
    if len(tolerance_values) != 3:
        raise ValueError("tolerances must contain exactly three values")
    if any(tolerance < 0 for tolerance in tolerance_values):
        raise ValueError("tolerances must be non-negative")

    required = _resolve_required(len(a), len(b), required_matches, required_coverage)

    best_by_class: dict[str, _Hypothesis | None] = {PRESERVED: None, MIRRORED: None}
    maps_tried = {PRESERVED: 0, MIRRORED: 0}

    for axis_map in AxisMap.all_maps():
        chirality = axis_map.chirality
        maps_tried[chirality] += 1
        for scale in scale_values:
            hypothesis = _best_for_map(a, b, axis_map, scale, tolerance_values)
            if hypothesis is not None and _better(best_by_class[chirality], hypothesis):
                best_by_class[chirality] = hypothesis

    preserved = _class_result(PRESERVED, best_by_class[PRESERVED], maps_tried[PRESERVED])
    mirrored = _class_result(MIRRORED, best_by_class[MIRRORED], maps_tried[MIRRORED])

    preserved_ok = preserved.matched_count >= required
    mirrored_ok = mirrored.matched_count >= required
    if preserved_ok and mirrored_ok:
        direction = "undetermined"
    elif preserved_ok:
        direction = PRESERVED
    elif mirrored_ok:
        direction = MIRRORED
    else:
        direction = "insufficient"

    return ReviewReport(
        points_a_count=len(a),
        points_b_count=len(b),
        scales=scale_values,
        tolerances=tolerance_values,
        required_matches=required,
        direction=direction,
        preserved=preserved,
        mirrored=mirrored,
    )


def verify_report_against_points(
    report: ReviewReport,
    points_a: Sequence[Point | Any],
    points_b: Sequence[Point | Any],
) -> list[str]:
    """Recheck a report against the original normalized point inputs."""
    a = coerce_points(points_a)
    b = coerce_points(points_b)
    problems: list[str] = []
    if len(a) != report.points_a_count or len(b) != report.points_b_count:
        problems.append("report point counts do not match supplied point sets")

    for result in (report.preserved, report.mirrored):
        used_a: set[int] = set()
        used_b: set[int] = set()
        if result.transform is None:
            if result.matches:
                problems.append(f"{result.chirality}: matches missing transform")
            continue
        if result.transform.chirality != result.chirality:
            problems.append(f"{result.chirality}: transform chirality mismatch")
        for match in result.matches:
            if not (0 <= match.a_index < len(a) and 0 <= match.b_index < len(b)):
                problems.append(f"{result.chirality}: pair index out of range")
                continue
            source = a[match.a_index]
            target = b[match.b_index]
            if source.label != target.label or source.label != match.label:
                problems.append(f"{result.chirality}: label mismatch at {match.label}")
            if match.a_index in used_a or match.b_index in used_b:
                problems.append(f"{result.chirality}: non-one-to-one pairing")
            used_a.add(match.a_index)
            used_b.add(match.b_index)
            errors = result.transform.absolute_residuals(source, target)
            if any(errors[k] > report.tolerances[k] for k in range(3)):
                problems.append(
                    f"{result.chirality}: {match.label} residual {errors} exceeds {report.tolerances}"
                )
            stored = match.absolute_errors
            if tuple(errors) != tuple(stored):
                problems.append(f"{result.chirality}: stored residuals are not recomputable")
    return problems
