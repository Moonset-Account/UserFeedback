"""Continuous-probability LP mode (larger instances / cross-checks).

This mode drops the denominator grid and lets every ``(class, length)`` choose
an arbitrary probability distribution over fitting envelopes. The resulting
problem is a linear program over the conditional probabilities ``a`` and the
shared visible distribution ``q``::

    minimise      sum_j p_j q_j
    subject to    sum_j a_{k,l,j} = 1                 for every (k, l)
                  q_j = sum_l w_{k,l} a_{k,l,j}      for every class k, envelope j
                  sum_j q_j = 1
                  a_{k,l,j} = 0 if c_j < l
                  a >= 0, q >= 0

The equality ``q_j = ...`` for *every* class is exactly the requirement that
all classes present the same visible capacity distribution.

Uses SciPy's HiGHS ``linprog`` (optional dependency). The core integer solver
in :mod:`envelope_plan.solver` is pure standard library and is the primary,
exact implementation required by the problem statement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .solver import (
    Envelope,
    InfeasibleError,
    InputError,
    normalize_envelopes,
    to_fraction,
)

__all__ = ["ContinuousPlan", "solve_continuous"]


@dataclass
class ContinuousPlan:
    """Result of the continuous LP solve."""

    envelopes: tuple[Envelope, ...]
    class_ids: tuple[Any, ...]
    visible: dict[Any, dict[int, float]]
    assignments: dict[Any, dict[int, dict[int, float]]]
    expected_postage: float
    q: tuple[float, ...]
    status: int
    message: str
    raw: Any = field(default=None, repr=False)

    def visible_equal(self, tolerance: float = 1e-9) -> bool:
        capacities = [env.capacity for env in self.envelopes]
        first = self.visible[self.class_ids[0]]
        reference = [first[cap] for cap in capacities]
        for cid in self.class_ids[1:]:
            values = [self.visible[cid][cap] for cap in capacities]
            if any(abs(a - b) > tolerance for a, b in zip(values, reference)):
                return False
        return True


def solve_continuous(
    distributions: Mapping[Any, Mapping[Any, Any]],
    envelopes: Sequence[Any],
    *,
    budget: Any = None,
) -> ContinuousPlan:
    """Solve the unconstrained-probability version via ``scipy.optimize.linprog``.

    Raises :class:`EnvelopePlanError` if scipy is unavailable,
    :class:`InputError` for malformed input, or :class:`InfeasibleError` if
    the LP reports infeasibility (which for validated inputs only happens for
    an impossible budget).
    """
    try:
        import numpy as np
        from scipy.optimize import linprog
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise InputError(
            "continuous mode requires scipy (and numpy); use mode='integer' "
            "for the pure-stdlib exact solver"
        ) from exc

    env_tuple, _merged = normalize_envelopes(envelopes)
    j_count = len(env_tuple)

    # Build normalized per-class groups with float weights and fit masks.
    class_data: list[tuple[Any, list[tuple[int, float, tuple[int, ...]]]]] = []
    for cid, distribution in distributions.items():
        if not isinstance(distribution, Mapping):
            raise InputError(f"distribution for class {cid!r} must be a mapping")
        entries: list[tuple[int, float]] = []
        total = 0.0
        for length, weight in distribution.items():
            if isinstance(length, bool) or not isinstance(length, int):
                raise InputError(
                    f"class {cid!r}: length keys must be integers, got {length!r}"
                )
            length_int = int(length)
            if length_int <= 0:
                raise InputError(f"class {cid!r}: lengths must be positive")
            wf = float(to_fraction(weight, f"weight class {cid!r} length {length_int}"))
            if wf < 0:
                raise InputError(f"class {cid!r}: negative weight for length {length_int}")
            if wf == 0.0:
                continue
            entries.append((length_int, wf))
            total += wf
        if not entries:
            raise InputError(
                f"class {cid!r}: distribution has no positive-probability lengths"
            )
        entries.sort(key=lambda item: item[0])
        if abs(total - 1.0) > 1e-12 and total > 0:
            entries = [(length, w / total) for length, w in entries]

        groups: list[tuple[int, float, tuple[int, ...]]] = []
        for length, weight in entries:
            fit = tuple(j for j, env in enumerate(env_tuple)
                        if env.capacity >= length)
            if not fit:
                raise InfeasibleError(
                    f"class {cid!r}: length {length} fits no envelope "
                    f"(largest capacity {env_tuple[-1].capacity})"
                )
            groups.append((length, weight, fit))
        class_data.append((cid, groups))

    # Variable layout: a-variables first (one per class/group/envelope),
    # then q_j for each envelope.
    a_index: dict[tuple[Any, int, int], int] = {}
    variable_count = 0
    group_ranges: list[tuple[Any, int, int]] = []  # cid, first a index, n groups
    for cid, groups in class_data:
        first = variable_count
        for gi, (_length, _w, fit) in enumerate(groups):
            for j in range(j_count):
                a_index[(cid, gi, j)] = variable_count
                variable_count += 1
        group_ranges.append((cid, first, len(groups)))

    q_start = variable_count
    total_variables = q_start + j_count

    c = np.zeros(total_variables, dtype=float)
    for j, env in enumerate(env_tuple):
        c[q_start + j] = env.postage_float

    bounds: list[tuple[float | None, float | None]] = [(0.0, None)] * total_variables
    for cid, groups in class_data:
        for gi, (_length, _w, fit) in enumerate(groups):
            fit_set = set(fit)
            for j in range(j_count):
                if j not in fit_set:
                    bounds[a_index[(cid, gi, j)]] = (0.0, 0.0)
    for j in range(j_count):
        bounds[q_start + j] = (0.0, 1.0)

    eq_rows: list[list[tuple[int, float]]] = []
    eq_rhs: list[float] = []

    # 1) each conditional row sums to 1.
    for cid, groups in class_data:
        for gi, (_length, _w, _fit) in enumerate(groups):
            row: list[tuple[int, float]] = []
            for j in range(j_count):
                row.append((a_index[(cid, gi, j)], 1.0))
            eq_rows.append(row)
            eq_rhs.append(1.0)

    # 2) q_j = sum_l w_{k,l} a_{k,l,j} for every class k and envelope j.
    for cid, groups in class_data:
        for j in range(j_count):
            row = [(q_start + j, 1.0)]
            for gi, (_length, weight, _fit) in enumerate(groups):
                row.append((a_index[(cid, gi, j)], -weight))
            eq_rows.append(row)
            eq_rhs.append(0.0)

    # 3) the visible distribution sums to 1.
    eq_rows.append([(q_start + j, 1.0) for j in range(j_count)])
    eq_rhs.append(1.0)

    a_eq = np.zeros((len(eq_rows), total_variables), dtype=float)
    b_eq = np.array(eq_rhs, dtype=float)
    for row_index, row in enumerate(eq_rows):
        for col, coefficient in row:
            a_eq[row_index, col] = coefficient

    a_ub = None
    b_ub = None
    if budget is not None:
        budget_f = to_fraction(budget, "budget")
        a_ub = np.zeros((1, total_variables), dtype=float)
        for j, env in enumerate(env_tuple):
            a_ub[0, q_start + j] = env.postage_float
        b_ub = np.array([float(budget_f)], dtype=float)

    result = linprog(
        c,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )

    if not result.success:
        if result.status == 2:
            raise InfeasibleError(
                f"continuous LP infeasible (likely budget too small): {result.message}"
            )
        raise InfeasibleError(f"continuous LP failed: {result.message}")

    x = result.x
    q_values = tuple(float(x[q_start + j]) for j in range(j_count))

    visible: dict[Any, dict[int, float]] = {}
    assignments: dict[Any, dict[int, dict[int, float]]] = {}
    for cid, groups in class_data:
        class_visible = {env.capacity: q_values[j] for j, env in enumerate(env_tuple)}
        visible[cid] = class_visible
        class_assignments: dict[int, dict[int, float]] = {}
        for gi, (length, _weight, _fit) in enumerate(groups):
            class_assignments[length] = {
                env_tuple[j].capacity: float(max(0.0, x[a_index[(cid, gi, j)]]))
                for j in range(j_count)
            }
        assignments[cid] = class_assignments

    expected = float(sum(q_values[j] * env_tuple[j].postage_float
                         for j in range(j_count)))

    return ContinuousPlan(
        envelopes=env_tuple,
        class_ids=tuple(cid for cid, _ in class_data),
        visible=visible,
        assignments=assignments,
        expected_postage=expected,
        q=q_values,
        status=int(result.status),
        message=str(result.message),
        raw=result,
    )
