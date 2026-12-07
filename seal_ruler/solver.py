"""Exact bound engines for the seal-ruler calibration problem.

Two complementary engines are provided:

1. :func:`chain_ratio_envelopes` solves the *cell-length* formulation exactly
   and in linear time.  Each cell stretch ratio ``r_i`` has an independent box
   ``[u_i, v_i]`` (derived from that cell's true-length interval and pixel
   width) and adjacent ratios are coupled by a change cap.  The feasible set
   is a boxed chain with Lipschitz (or multiplicative) edge constraints; the
   pointwise smallest/largest feasible ratio vectors are 1-D distance
   transforms and give the exact global min/max of any traversal-weighted
   sum with non-negative weights.

2. :func:`solve_lp_min` is a small stdlib-only two-phase simplex used for the
   literal *tick-coordinate interval* formulation, where interval boxes sit
   on knot true coordinates ``T_k`` and the ratio cap is a linear constraint
   on differences of ``T``.  The same LP is also used by the optional
   cross-check test against SciPy.

No third-party package is imported by this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

# ---------------------------------------------------------------------------
# Chain envelope (cell-length formulation)
# ---------------------------------------------------------------------------


@dataclass
class ChainEnvelope:
    """Result of propagating ratio boxes through the adjacent-change cap."""

    ratio_low: list[float]
    ratio_high: list[float]
    feasible: bool
    # Pairwise compatibility diagnostics (max violation of the cap by the
    # extreme vectors, useful for reports/tests).
    max_abs_cap_violation_low: float = 0.0
    max_abs_cap_violation_high: float = 0.0
    infeasible_reason: str | None = None


def _abs_envelope(
    u: Sequence[float], v: Sequence[float], cap: float
) -> tuple[list[float], list[float]]:
    n = len(u)
    lo = [float(x) for x in u]
    hi = [float(x) for x in v]

    # Pointwise minimal feasible vector: m_i = max_j (u_j - cap*|i-j|).
    m = lo[:]
    for i in range(1, n):  # forward sweep: sources j <= i
        candidate = m[i - 1] - cap
        if candidate > m[i]:
            m[i] = candidate
    for i in range(n - 2, -1, -1):  # backward sweep: sources j >= i
        candidate = m[i + 1] - cap
        if candidate > m[i]:
            m[i] = candidate

    # Pointwise maximal feasible vector: M_i = min_j (v_j + cap*|i-j|).
    M = hi[:]
    for i in range(1, n):
        candidate = M[i - 1] + cap
        if candidate < M[i]:
            M[i] = candidate
    for i in range(n - 2, -1, -1):
        candidate = M[i + 1] + cap
        if candidate < M[i]:
            M[i] = candidate
    return m, M


def _relative_envelope(
    u: Sequence[float], v: Sequence[float], eta: float
) -> tuple[list[float], list[float]]:
    q = 1.0 + float(eta)
    n = len(u)
    lo = [float(x) for x in u]
    hi = [float(x) for x in v]

    # m_i = max_j u_j / q^|i-j|
    m = lo[:]
    for i in range(1, n):
        candidate = m[i - 1] / q
        if candidate > m[i]:
            m[i] = candidate
    for i in range(n - 2, -1, -1):
        candidate = m[i + 1] / q
        if candidate > m[i]:
            m[i] = candidate

    # M_i = min_j v_j * q^|i-j|
    M = hi[:]
    for i in range(1, n):
        candidate = M[i - 1] * q
        if candidate < M[i]:
            M[i] = candidate
    for i in range(n - 2, -1, -1):
        candidate = M[i + 1] * q
        if candidate < M[i]:
            M[i] = candidate
    return m, M


def chain_ratio_envelopes(
    ratio_box_low: Sequence[float],
    ratio_box_high: Sequence[float],
    change_limit: float | None,
    change_mode: str = "absolute",
    *,
    tolerance: float = 1e-10,
) -> ChainEnvelope:
    """Compute tight feasible per-cell stretch-ratio envelopes.

    Parameters
    ----------
    ratio_box_low, ratio_box_high:
        Per-cell ratio interval ``[u_i, v_i]`` with ``u_i <= v_i`` and
        ``u_i > 0`` for the relative mode.
    change_limit:
        Cap on adjacent ratio change.  For ``mode="absolute"`` this is
        ``kappa`` with ``|r_{i+1}-r_i| <= kappa`` in ratio units
        (true-length per pixel).  For ``mode="relative"`` this is ``eta``
        with ``r_{i+1} <= (1+eta) r_i`` and ``r_i <= (1+eta) r_{i+1}``.
        ``None`` means no coupling cap.
    """
    u = [float(x) for x in ratio_box_low]
    v = [float(x) for x in ratio_box_high]
    n = len(u)
    if n == 0:
        raise ValueError("at least one cell is required")
    for i, (a, b) in enumerate(zip(u, v)):
        if not (math.isfinite(a) and math.isfinite(b)):
            raise ValueError(f"ratio box {i} contains non-finite values")
        if a > b * (1.0 + 1e-12) + 1e-15:
            raise ValueError(f"ratio box {i} has low {a} > high {b}")
        if change_mode == "relative" and a <= 0.0:
            raise ValueError("relative change mode requires positive ratio boxes")

    if change_limit is None or (
        isinstance(change_limit, float) and math.isinf(change_limit)
    ):
        return ChainEnvelope(
            ratio_low=u, ratio_high=v, feasible=True,
            max_abs_cap_violation_low=0.0,
            max_abs_cap_violation_high=0.0,
        )

    cap = float(change_limit)
    if not math.isfinite(cap) or cap < 0.0:
        raise ValueError("change_limit must be a finite non-negative number")

    if change_mode == "absolute":
        m, M = _abs_envelope(u, v, cap)
    elif change_mode == "relative":
        m, M = _relative_envelope(u, v, cap)
    else:
        raise ValueError(
            f"unknown change_mode {change_mode!r}; expected 'absolute' or 'relative'"
        )

    scale = max(1.0, max(max(abs(x) for x in u), max(abs(x) for x in v)))
    eps = tolerance * scale

    feasible = all(m[i] <= v[i] + eps for i in range(n)) and all(
        M[i] >= u[i] - eps for i in range(n)
    )
    reason = None
    if not feasible:
        bad = [i for i in range(n) if m[i] > v[i] + eps]
        reason = (
            "no stretch-ratio chain satisfies the per-cell intervals and the "
            f"adjacent-change cap; conflicting cell(s) {bad[:5]}"
            + ("..." if len(bad) > 5 else "")
        )

    viol_lo = _cap_violation(m, cap, change_mode)
    viol_hi = _cap_violation(M, cap, change_mode)

    # Snap tiny numerical overshoots back into the boxes/envelope so that
    # downstream interval arithmetic stays ordered.
    m = [min(max(x, u[i] - eps), v[i] + eps) for i, x in enumerate(m)]
    M = [min(max(x, u[i] - eps), v[i] + eps) for i, x in enumerate(M)]
    return ChainEnvelope(
        ratio_low=m,
        ratio_high=M,
        feasible=feasible,
        max_abs_cap_violation_low=viol_lo,
        max_abs_cap_violation_high=viol_hi,
        infeasible_reason=reason,
    )


def _cap_violation(r: Sequence[float], cap: float, mode: str) -> float:
    worst = 0.0
    for i in range(len(r) - 1):
        if mode == "absolute":
            worst = max(worst, abs(r[i + 1] - r[i]) - cap)
        else:
            q = 1.0 + cap
            worst = max(
                worst,
                r[i + 1] / r[i] - q,
                r[i] / r[i + 1] - q,
            )
    return max(0.0, worst)


# ---------------------------------------------------------------------------
# Minimal two-phase simplex (standard library only)
# ---------------------------------------------------------------------------


@dataclass
class LPResult:
    status: str  # "optimal" | "infeasible" | "unbounded"
    x: list[float] | None = None
    objective: float | None = None
    iterations: int = 0
    diagnostics: dict = field(default_factory=dict)


def _pivot(tableau: list[list[float]], row: int, col: int) -> None:
    pivot = tableau[row][col]
    if abs(pivot) < 1e-15:
        raise RuntimeError("simplex pivot element too small")
    prow = tableau[row]
    for j in range(len(prow)):
        prow[j] /= pivot
    prow[col] = 1.0
    for i, other in enumerate(tableau):
        if i == row:
            continue
        factor = other[col]
        if factor != 0.0:
            for j in range(len(other)):
                other[j] -= factor * prow[j]
        other[col] = 0.0


def _simplex_max(
    tab: list[list[float]],
    basis: list[int],
    n_var_cols: int,
    *,
    rc_eps: float = 1e-11,
    pivot_eps: float = 1e-12,
    max_iter: int = 10000,
) -> tuple[str, int]:
    """Run maximization simplex on a tableau whose last row is the objective.

    Convention: the objective row stores ``-C`` for the maximized objective
    ``C*x`` (plus a RHS).  A column enters on the first (Bland) negative
    reduced cost; the leaving row is the minimum-ratio row with a positive
    pivot entry, ties broken by the smallest basic column index (Bland).
    """
    m = len(basis)
    iterations = 0
    rhs_col = len(tab[0]) - 1
    while iterations < max_iter:
        obj = tab[-1]
        enter = -1
        for j in range(n_var_cols):
            if obj[j] < -rc_eps:
                enter = j
                break
        if enter < 0:
            return "optimal", iterations

        leave = -1
        best_ratio = math.inf
        for i in range(m):
            aij = tab[i][enter]
            if aij > pivot_eps:
                ratio = tab[i][rhs_col] / aij
                if ratio < -1e-12:
                    # Numerical noise on a degenerate row; treat as ~0.
                    ratio = 0.0
                if ratio < best_ratio - 1e-12 or (
                    abs(ratio - best_ratio) <= 1e-12
                    and leave >= 0
                    and basis[i] < basis[leave]
                ):
                    best_ratio = ratio
                    leave = i
        if leave < 0:
            return "unbounded", iterations
        _pivot(tab, leave, enter)
        basis[leave] = enter
        iterations += 1
    return "max_iter", iterations


def solve_lp_min(
    c: Sequence[float],
    A_ub: Sequence[Sequence[float]],
    b_ub: Sequence[float],
    bounds: Sequence[tuple[float, float]],
    *,
    feasibility_tol: float = 1e-8,
) -> LPResult:
    """Minimize ``c·x`` subject to ``A_ub x <= b_ub`` and finite ``bounds``.

    All bounds must be finite ``(lo, hi)`` with ``lo <= hi``.  The lower
    bounds are absorbed by the shift ``y = x - lo >= 0``; upper bounds are
    added as inequality rows.  A two-phase simplex with artificial variables
    handles rows with negative transformed right-hand sides (which is how
    inconsistent calibration constraints surface).
    """
    n = len(c)
    c = [float(v) for v in c]
    bounds = [(float(lo), float(hi)) for lo, hi in bounds]
    if len(bounds) != n:
        raise ValueError("bounds length must match c length")
    for j, (lo, hi) in enumerate(bounds):
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raise ValueError(f"variable {j} bounds must be finite")
        if lo > hi + 1e-12:
            raise ValueError(f"variable {j} has lo {lo} > hi {hi}")

    lo = [b[0] for b in bounds]
    widths = [max(0.0, b[1] - b[0]) for b in bounds]

    # Transform constraint rows: x = lo + y.
    A: list[list[float]] = []
    b: list[float] = []
    for row, rhs in zip(A_ub, b_ub):
        row = [float(v) for v in row]
        if len(row) != n:
            raise ValueError("A_ub row length must match number of variables")
        A.append(row)
        shift = sum(row[j] * lo[j] for j in range(n))
        b.append(float(rhs) - shift)
    # Upper bound rows y_j <= width_j.
    for j in range(n):
        row = [0.0] * n
        row[j] = 1.0
        A.append(row)
        b.append(widths[j])

    m = len(A)
    # Classify negative-RHS rows and allocate one artificial each.
    neg_rows = [i for i in range(m) if b[i] < 0.0]
    na = len(neg_rows)
    n_slack = m
    n_art = na
    n_cols = n + n_slack + n_art
    rhs_col = n_cols

    tab = [[0.0] * (n_cols + 1) for _ in range(m + 1)]
    basis: list[int] = [-1] * m
    art_col_of_row: dict[int, int] = {}
    art_set: set[int] = set()

    art_idx = 0
    for i in range(m):
        for j in range(n):
            tab[i][j] = A[i][j]
        tab[i][n + i] = 1.0  # slack
        tab[i][rhs_col] = b[i]
        if b[i] < 0.0:
            # Flip the equation so the RHS is positive; the slack coefficient
            # becomes -1 and an artificial variable is the initial basic var.
            for j in range(n):
                tab[i][j] = -A[i][j]
            tab[i][n + i] = -1.0
            ac = n + n_slack + art_idx
            tab[i][ac] = 1.0
            tab[i][rhs_col] = -b[i]
            basis[i] = ac
            art_col_of_row[i] = ac
            art_set.add(ac)
            art_idx += 1
        else:
            basis[i] = n + i

    # Phase I objective: maximize -sum(artificial).  Bottom row stores -C.
    obj = tab[m]
    for ac in art_set:
        obj[ac] = 1.0  # -C with C_art = -1
    # Normalize basic columns in the objective row.
    for i in range(m):
        bc = basis[i]
        factor = obj[bc]
        if factor != 0.0:
            row = tab[i]
            for j in range(n_cols + 1):
                obj[j] -= factor * row[j]
            obj[bc] = 0.0

    status, it1 = _simplex_max(tab, basis, n_cols)
    if status != "optimal":
        return LPResult(status="infeasible" if status == "max_iter" else status,
                        iterations=it1,
                        diagnostics={"phase": 1, "simplex_status": status})

    art_sum = 0.0
    for i in range(m):
        if basis[i] in art_set:
            art_sum += max(0.0, tab[i][rhs_col])
    scale = max(1.0, max(abs(v) for row in tab[:m] for v in row[:rhs_col])
                if m else 1.0)
    if art_sum > feasibility_tol * scale:
        return LPResult(
            status="infeasible",
            iterations=it1,
            diagnostics={"phase": 1, "artificial_sum": art_sum},
        )

    # Drive any still-basic (degenerate, ~zero) artificial out of basis,
    # then drop redundant rows and artificial columns for phase II.
    active_rows: list[int] = []
    dropped_rows: list[int] = []
    for i in range(m):
        bc = basis[i]
        if bc in art_set:
            # Degenerate artificial at zero: pivot on a real structural col.
            candidates = [
                (abs(tab[i][j]), j)
                for j in range(n + n_slack)
                if abs(tab[i][j]) > 1e-10
            ]
            if not candidates:
                dropped_rows.append(i)
                continue
            _, enter = max(candidates)
            _pivot(tab, i, enter)
            basis[i] = enter
        active_rows.append(i)

    keep_cols = list(range(n + n_slack))  # drop artificial columns
    n2 = len(active_rows)
    tab2 = [[0.0] * (len(keep_cols) + 1) for _ in range(n2 + 1)]
    basis2: list[int] = []
    for r, i in enumerate(active_rows):
        for col, j in enumerate(keep_cols):
            tab2[r][col] = tab[i][j]
        tab2[r][-1] = tab[i][rhs_col]
        basis2.append(basis[i])

    # Phase II objective: minimize c.x  <=>  maximize C = -c on shifted y.
    # Tableau bottom convention stores -C = +c for the y columns.
    obj2 = tab2[n2]
    for j in range(n):
        obj2[j] = c[j]
    for r in range(n2):
        bc = basis2[r]
        factor = obj2[bc]
        if factor != 0.0:
            row = tab2[r]
            for j in range(len(tab2[0])):
                obj2[j] -= factor * row[j]
            obj2[bc] = 0.0

    status2, it2 = _simplex_max(tab2, basis2, len(keep_cols))
    iterations = it1 + it2
    if status2 == "unbounded":
        return LPResult(status="unbounded", iterations=iterations,
                       diagnostics={"phase": 2})
    if status2 == "max_iter":
        return LPResult(status="infeasible", iterations=iterations,
                        diagnostics={"phase": 2, "simplex_status": status2})

    y = [0.0] * n
    rhs2 = len(tab2[0]) - 1
    for r, bc in enumerate(basis2):
        if 0 <= bc < n:
            y[bc] = tab2[r][rhs2]
    x = [lo[j] + y[j] for j in range(n)]
    # Clamp tiny violations of the shift bounds from pivot noise.
    for j in range(n):
        if x[j] < lo[j] and x[j] > lo[j] - 1e-9 * max(1.0, abs(lo[j])):
            x[j] = lo[j]
        if x[j] > bounds[j][1] and x[j] < bounds[j][1] + 1e-9 * max(1.0, abs(bounds[j][1])):
            x[j] = bounds[j][1]
    objective = sum(c[j] * x[j] for j in range(n))
    return LPResult(status="optimal", x=x, objective=objective,
                    iterations=iterations,
                    diagnostics={"dropped_rows": len(dropped_rows)})
