"""Data model for the privacy-verification library.

A *template* is a bounded small-integer vector ``x = (x_0, ..., x_{n-1})``
with ``1 <= n <= 10`` and per-dimension inclusive integer bounds
``lo_i <= x_i <= hi_i``.

A *public marker* is one of:

* :class:`IntervalMarker` -- a weighted sum lies in a half-open interval
  ``lower <= sum(w_i * x_i) < upper``;
* :class:`DistanceMarker` -- the squared distance of ``x`` to two public
  centers is compared (smaller / equal / ...).  Because both centers are
  constants, the difference of the two squared distances is a *linear*
  form in ``x``, so every marker compiles to bounded integer linear
  inequalities (see :mod:`privacy_verify.constraints`).

Only the Python standard library is used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

MAX_DIMENSIONS = 10

#: Canonical relation tokens accepted by :class:`DistanceMarker`.
RELATION_ALIASES: dict[str, str] = {
    "lt": "lt",
    "<": "lt",
    "smaller": "lt",
    "smaller_than": "lt",
    "less": "lt",
    "closer_a": "lt",
    "a_lt_b": "lt",
    "a_closer": "lt",
    "le": "le",
    "<=": "le",
    "leq": "le",
    "lte": "le",
    "a_le_b": "le",
    "eq": "eq",
    "=": "eq",
    "==": "eq",
    "equal": "eq",
    "equals": "eq",
    "equal_distance": "eq",
    "same": "eq",
    "ge": "ge",
    ">=": "ge",
    "geq": "ge",
    "gte": "ge",
    "a_ge_b": "ge",
    "gt": "gt",
    ">": "gt",
    "greater": "gt",
    "greater_than": "gt",
    "farther_a": "gt",
    "a_gt_b": "gt",
}

#: Relations where distance to center A is strictly/non-strictly below B.
NEGATIVE_DIFF_RELATIONS = frozenset({"lt", "le"})
EQUAL_RELATION = "eq"


class SpecError(ValueError):
    """Raised when a problem specification is malformed."""


def as_int(value: Any, what: str) -> int:
    """Coerce ``value`` to a strict Python ``int`` (booleans are accepted)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    raise SpecError(f"{what} must be an integer, got {type(value).__name__}: {value!r}")


def normalize_relation(relation: Any) -> str:
    """Normalize a human/JSON relation token to ``lt|le|eq|ge|gt``."""
    if not isinstance(relation, str):
        raise SpecError(
            f"distance relation must be a string such as 'lt' or 'eq', got {relation!r}"
        )
    key = relation.strip().lower().replace(" ", "_")
    try:
        return RELATION_ALIASES[key]
    except KeyError as exc:
        raise SpecError(
            f"unknown distance relation {relation!r}; expected one of "
            "'lt', 'le', 'eq', 'ge', 'gt' (or symbolic equivalents)"
        ) from exc


def weights_from_spec(weights: Any, n: int) -> tuple[int, ...]:
    """Normalize a weight specification to a length-``n`` integer tuple.

    Accepts a sequence of length ``n`` or a mapping ``{dimension: weight}``
    (JSON object keys are strings and are parsed as dimension indices).
    """
    if isinstance(weights, Mapping):
        out = [0] * n
        for key, val in weights.items():
            try:
                idx = int(key)
            except (TypeError, ValueError) as exc:
                raise SpecError(f"weight dimension key must be an integer, got {key!r}") from exc
            if not 0 <= idx < n:
                raise SpecError(f"weight dimension index {idx} out of range [0, {n - 1}]")
            out[idx] = as_int(val, f"weight[{idx}]")
        return tuple(out)
    if isinstance(weights, (list, tuple)):
        if len(weights) != n:
            raise SpecError(
                f"weights must have length {n} (one per dimension), got {len(weights)}"
            )
        return tuple(as_int(w, f"weights[{i}]") for i, w in enumerate(weights))
    raise SpecError(
        "weights must be a sequence of integers (length n) or a mapping "
        f"{{dimension: weight}}, got {type(weights).__name__}"
    )


def centers_from_spec(centers: Any, n: int, what: str) -> tuple[int, ...]:
    if isinstance(centers, Mapping):
        # Allow {"0": x, ...} style sparse? Centers are full vectors; still
        # accept mappings for symmetry with weights.
        out = [0] * n
        for key, val in centers.items():
            idx = int(key)
            if not 0 <= idx < n:
                raise SpecError(f"{what} dimension index {idx} out of range")
            out[idx] = as_int(val, f"{what}[{idx}]")
        return tuple(out)
    if isinstance(centers, (list, tuple)):
        if len(centers) != n:
            raise SpecError(f"{what} must have length {n}, got {len(centers)}")
        return tuple(as_int(c, f"{what}[{i}]") for i, c in enumerate(centers))
    raise SpecError(f"{what} must be a sequence of {n} integers, got {type(centers).__name__}")


@dataclass(frozen=True)
class IntervalMarker:
    """Public marker: ``lower <= sum(weights_i * x_i) < upper``.

    The interval is half-open on the right: ``upper`` itself is excluded.
    Endpoints and weights are arbitrary integers; an empty interval such as
    ``[5, 3)`` or ``[2, 2)`` is legal input and simply makes the marker
    unsatisfiable (useful for contradiction diagnostics).
    """

    weights: tuple[int, ...]
    lower: int
    upper: int
    label: str | None = None
    kind: str = field(default="interval", init=False)

    def __init__(
        self,
        weights: Sequence[int] | Mapping[Any, int],
        lower: int,
        upper: int,
        label: str | None = None,
        n: int | None = None,
    ) -> None:
        if n is None:
            if isinstance(weights, Mapping):
                raise SpecError(
                    "mapping weights require explicit n= when constructing "
                    "IntervalMarker directly"
                )
            n = len(weights)  # type: ignore[arg-type]
        w = weights_from_spec(weights, n)
        object.__setattr__(self, "weights", w)
        object.__setattr__(self, "lower", as_int(lower, "lower"))
        object.__setattr__(self, "upper", as_int(upper, "upper"))
        object.__setattr__(self, "label", str(label) if label is not None else None)
        object.__setattr__(self, "kind", "interval")

    @property
    def summary(self) -> str:
        w = _format_linear(self.weights, "x")
        return f"{self.lower} <= {w} < {self.upper}"


@dataclass(frozen=True)
class DistanceMarker:
    """Public marker comparing squared distances to two public centers.

    ``relation="lt"`` declares ``||x - center_a||^2 < ||x - center_b||^2``;
    ``"eq"`` declares equality.  The full alias family (``le/ge/gt``) is
    accepted for completeness; swapping the centers reverses the relation.
    """

    center_a: tuple[int, ...]
    center_b: tuple[int, ...]
    relation: str = "lt"
    label: str | None = None
    kind: str = field(default="distance", init=False)

    def __init__(
        self,
        center_a: Sequence[int],
        center_b: Sequence[int],
        relation: str = "lt",
        label: str | None = None,
    ) -> None:
        n = len(center_a)
        if len(center_b) != n:
            raise SpecError(
                f"center_a and center_b must have the same length, got {n} and {len(center_b)}"
            )
        object.__setattr__(self, "center_a", centers_from_spec(center_a, n, "center_a"))
        object.__setattr__(self, "center_b", centers_from_spec(center_b, n, "center_b"))
        object.__setattr__(self, "relation", normalize_relation(relation))
        object.__setattr__(self, "label", str(label) if label is not None else None)
        object.__setattr__(self, "kind", "distance")

    @property
    def summary(self) -> str:
        rel_sym = {"lt": "<", "le": "<=", "eq": "=", "ge": ">=", "gt": ">"}[self.relation]
        return (
            f"dist^2(x, A={_format_vec(self.center_a)}) {rel_sym} "
            f"dist^2(x, B={_format_vec(self.center_b)})"
        )


Marker = IntervalMarker | DistanceMarker


@dataclass
class TemplateProblem:
    """A bounded integer template together with its public markers.

    Parameters
    ----------
    n:
        Number of dimensions, ``1 <= n <= 10``.
    bounds:
        Inclusive ``(lower, upper)`` integer bound per dimension.
    markers:
        Ordered public markers; their list index is the stable marker id
        used by subset/conflict reports.
    sensitive:
        Index of the sensitive dimension (0-based).
    name:
        Optional human-readable name.
    """

    n: int
    bounds: tuple[tuple[int, int], ...]
    markers: tuple[Marker, ...]
    sensitive: int
    name: str | None = None
    _row_cache: dict[int, tuple[Any, ...]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.n = as_int(self.n, "dimensions")
        if not 1 <= self.n <= MAX_DIMENSIONS:
            raise SpecError(f"dimensions must be in [1, {MAX_DIMENSIONS}], got {self.n}")
        if not isinstance(self.bounds, (list, tuple)) or len(self.bounds) != self.n:
            raise SpecError(f"bounds must contain exactly {self.n} pairs")
        norm_bounds: list[tuple[int, int]] = []
        for i, pair in enumerate(self.bounds):
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise SpecError(f"bounds[{i}] must be a [lower, upper] pair")
            lo, hi = as_int(pair[0], f"bounds[{i}][0]"), as_int(pair[1], f"bounds[{i}][1]")
            if lo > hi:
                raise SpecError(f"bounds[{i}] has lower={lo} > upper={hi}")
            norm_bounds.append((lo, hi))
        self.bounds = tuple(norm_bounds)

        if not isinstance(self.markers, (list, tuple)):
            raise SpecError("markers must be a sequence")
        norm_markers: list[Marker] = []
        for i, marker in enumerate(self.markers):
            if not isinstance(marker, (IntervalMarker, DistanceMarker)):
                raise SpecError(f"markers[{i}] must be an IntervalMarker or DistanceMarker")
            if isinstance(marker, IntervalMarker) and len(marker.weights) != self.n:
                raise SpecError(
                    f"markers[{i}] ({marker.label or 'interval'}) has {len(marker.weights)} "
                    f"weights but problem has n={self.n} dimensions"
                )
            if isinstance(marker, DistanceMarker):
                if len(marker.center_a) != self.n or len(marker.center_b) != self.n:
                    raise SpecError(f"markers[{i}] ({marker.label or 'distance'}) centers must match n={self.n}")
            norm_markers.append(marker)
        self.markers = tuple(norm_markers)

        self.sensitive = as_int(self.sensitive, "sensitive")
        if not 0 <= self.sensitive < self.n:
            raise SpecError(
                f"sensitive index {self.sensitive} out of range [0, {self.n - 1}]"
            )
        if self.name is not None:
            self.name = str(self.name)

    # -- convenience -------------------------------------------------------

    def marker_label(self, index: int) -> str:
        marker = self.markers[index]
        return marker.label if marker.label is not None else f"marker-{index}"

    def marker_description(self, index: int) -> str:
        marker = self.markers[index]
        return f"[{index}] {marker.label or 'unlabeled'}: {marker.summary}"

    def row_groups(self, indices: Sequence[int]) -> tuple[tuple[Any, ...], ...]:
        """Compile and cache inequality rows for the given marker indices."""
        from .constraints import compile_marker

        groups: list[tuple[Any, ...]] = []
        for idx in indices:
            if not 0 <= idx < len(self.markers):
                raise SpecError(f"marker index {idx} out of range [0, {len(self.markers) - 1}]")
            cached = self._row_cache.get(idx)
            if cached is None:
                cached = compile_marker(self.markers[idx], self.n, idx)
                self._row_cache[idx] = cached
            groups.append(cached)
        return tuple(groups)

    def rows_for(self, indices: Sequence[int]) -> tuple[Any, ...]:
        """Return all compiled ``LeRow`` constraints for ``indices``."""
        rows: list[Any] = []
        for group in self.row_groups(indices):
            rows.extend(group)
        return tuple(rows)

    def all_rows(self) -> tuple[Any, ...]:
        return self.rows_for(range(len(self.markers)))

    def all_marker_indices(self) -> tuple[int, ...]:
        return tuple(range(len(self.markers)))


# ---------------------------------------------------------------------------
# Raw marker semantics (independent evaluation path used by the brute-force
# test oracle and by public witness verification).
# ---------------------------------------------------------------------------

def marker_holds(marker: Marker, x: Sequence[int]) -> bool:
    """Evaluate a marker directly against a concrete vector ``x``."""
    expected_len = len(marker.weights) if isinstance(marker, IntervalMarker) else len(marker.center_a)
    if len(x) != expected_len:
        raise SpecError(f"vector length {len(x)} does not match marker dimension {expected_len}")
    if isinstance(marker, IntervalMarker):
        total = sum(w * v for w, v in zip(marker.weights, x))
        return marker.lower <= total < marker.upper
    dist_a = sum((v - c) ** 2 for v, c in zip(x, marker.center_a))
    dist_b = sum((v - c) ** 2 for v, c in zip(x, marker.center_b))
    relation = marker.relation
    if relation == "lt":
        return dist_a < dist_b
    if relation == "le":
        return dist_a <= dist_b
    if relation == "eq":
        return dist_a == dist_b
    if relation == "ge":
        return dist_a >= dist_b
    if relation == "gt":
        return dist_a > dist_b
    raise SpecError(f"unhandled relation {relation!r}")  # pragma: no cover


@dataclass(frozen=True)
class AssignmentCheck:
    ok: bool
    violations: tuple[str, ...]


def check_assignment(problem: TemplateProblem, x: Sequence[Any]) -> AssignmentCheck:
    """Independently verify a candidate witness against bounds and markers.

    Uses the raw marker formulas rather than the compiled inequality rows.
    """
    violations: list[str] = []
    if len(x) != problem.n:
        violations.append(f"vector length {len(x)} != dimensions {problem.n}")
        return AssignmentCheck(False, tuple(violations))
    values: list[int] = []
    for i, raw in enumerate(x):
        try:
            value = as_int(raw, f"x[{i}]")
        except SpecError as exc:
            violations.append(str(exc))
            values.append(0)
            continue
        lo, hi = problem.bounds[i]
        if not lo <= value <= hi:
            violations.append(f"x[{i}]={value} outside bounds [{lo}, {hi}]")
        values.append(value)
    for idx, marker in enumerate(problem.markers):
        try:
            if not marker_holds(marker, values):
                violations.append(f"marker {idx} ({problem.marker_label(idx)}) not satisfied: {marker.summary}")
        except SpecError as exc:
            violations.append(f"marker {idx} evaluation error: {exc}")
    return AssignmentCheck(not violations, tuple(violations))


# ---------------------------------------------------------------------------
# JSON specification loading
# ---------------------------------------------------------------------------

def _marker_from_dict(data: Mapping[str, Any], n: int) -> Marker:
    if not isinstance(data, Mapping):
        raise SpecError(f"marker spec must be an object, got {type(data).__name__}")
    kind = str(data.get("type", data.get("kind", ""))).strip().lower()
    label = data.get("label", data.get("name"))
    label = str(label) if label is not None else None
    if kind in ("interval", "bin", "weighted_sum", "range"):
        if "weights" not in data:
            raise SpecError("interval marker requires 'weights'")
        weights = weights_from_spec(data["weights"], n)
        if "lower" not in data or "upper" not in data:
            raise SpecError("interval marker requires integer 'lower' and 'upper'")
        return IntervalMarker(
            weights,
            as_int(data["lower"], "lower"),
            as_int(data["upper"], "upper"),
            label=label,
            n=n,
        )
    if kind in ("distance", "distance_comparison", "squared_distance", "dist"):
        if "center_a" in data and "center_b" in data:
            ca, cb = data["center_a"], data["center_b"]
        elif "centers" in data:
            centers = data["centers"]
            if not isinstance(centers, (list, tuple)) or len(centers) != 2:
                raise SpecError("distance marker 'centers' must be [center_a, center_b]")
            ca, cb = centers
        else:
            raise SpecError("distance marker requires 'center_a' and 'center_b' (or 'centers')")
        relation = data.get("relation", data.get("op", "lt"))
        return DistanceMarker(ca, cb, relation=relation, label=label)
    raise SpecError(
        f"unknown marker type {kind!r}; expected 'interval' or 'distance'"
    )


def problem_from_dict(data: Mapping[str, Any]) -> TemplateProblem:
    """Build a :class:`TemplateProblem` from a JSON-friendly mapping."""
    if not isinstance(data, Mapping):
        raise SpecError(f"spec must be a JSON object, got {type(data).__name__}")
    n = as_int(data.get("dimensions", data.get("n")), "dimensions")
    if "bounds" not in data:
        raise SpecError("spec requires 'bounds': a list of [lower, upper] pairs")
    raw_bounds = data["bounds"]
    if isinstance(raw_bounds, Mapping):
        # Allow {"0": [lo,hi], ...}? Keep strict list for clarity.
        raise SpecError("'bounds' must be a list of [lower, upper] pairs")
    bounds = tuple((as_int(pair[0], "bound lower"), as_int(pair[1], "bound upper"))
                  for pair in raw_bounds)
    sensitive = data.get("sensitive", data.get("sensitive_dimension"))
    if sensitive is None:
        raise SpecError("spec requires 'sensitive' (0-based dimension index)")
    raw_markers = data.get("markers", [])
    if not isinstance(raw_markers, (list, tuple)):
        raise SpecError("'markers' must be a list")
    markers = tuple(_marker_from_dict(m, n) for m in raw_markers)
    name = data.get("name")
    return TemplateProblem(
        n=n,
        bounds=bounds,
        markers=markers,
        sensitive=as_int(sensitive, "sensitive"),
        name=str(name) if name is not None else None,
    )


def load_problem(path: str | Path) -> TemplateProblem:
    """Load a problem specification from a UTF-8 JSON file."""
    text = Path(path).read_text(encoding="utf-8")
    return problem_from_dict(json.loads(text))


def _format_linear(coeffs: Sequence[int], var: str = "x") -> str:
    terms: list[str] = []
    for i, c in enumerate(coeffs):
        if c == 0:
            continue
        if c == 1:
            terms.append(f"{var}{i}")
        elif c == -1:
            terms.append(f"-{var}{i}")
        else:
            terms.append(f"{c}*{var}{i}")
    if not terms:
        return "0"
    out = terms[0]
    for term in terms[1:]:
        if term.startswith("-"):
            out += " - " + term[1:]
        else:
            out += " + " + term
    return out


def _format_vec(vec: Sequence[int]) -> str:
    return "(" + ", ".join(str(v) for v in vec) + ")"
