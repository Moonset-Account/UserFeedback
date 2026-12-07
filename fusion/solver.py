"""Constrained weighted least-squares solver and solution-set ranges.

The fusion problem is

    minimize    sum_i  w_i * (a_i . x - b_i)^2
    subject to  sum(x) = 1,  x >= 0

where each row ``a_i`` is the 0/1 indicator of the leaves below one reported
(parent or leaf) class and ``b_i`` the reported probability.  Classes a model
did not report simply contribute no row -- they are *missing*, not zero.

The minimizer is found with an active-set method.  Because the objective is a
convex quadratic, the full solution set is

    { x >= 0 : sum(x) = 1, M x = M x* }

with ``M = diag(sqrt(w)) A`` and ``x*`` any minimizer, so the per-leaf value
range of the optimal set is obtained by solving two small LPs per leaf with a
two-phase simplex method (Bland's rule).  Pure Python, no dependencies.
"""
from __future__ import annotations

import math

_TOL = 1e-10
_KKT_TOL = 1e-8
_MAX_ITER = 100000


# ---------------------------------------------------------------------------
# small linear-algebra helpers
# ---------------------------------------------------------------------------

def _solve_linear(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Solve ``matrix x = rhs`` via Gaussian elimination with partial pivoting.

    Returns ``None`` when the matrix is numerically singular.
    """
    n = len(matrix)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            return None
        aug[col], aug[piv] = aug[piv], aug[col]
        for r in range(col + 1, n):
            f = aug[r][col] / aug[col][col]
            if f:
                for c in range(col, n + 1):
                    aug[r][c] -= f * aug[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = aug[i][n]
        for j in range(i + 1, n):
            s -= aug[i][j] * x[j]
        x[i] = s / aug[i][i]
    return x


def _eq_ls(
    rows: list[list[float]],
    targets: list[float],
    weights: list[float],
    free: list[int],
    n: int,
) -> list[float]:
    """Minimize the weighted LSQ over the subspace ``x_j = 0`` for ``j`` not in
    ``free``, subject to ``sum(x) = 1``.  Returns a full length-``n`` vector."""
    k = len(free)
    if k == 1:
        x = [0.0] * n
        x[free[0]] = 1.0
        return x
    h = [[0.0] * k for _ in range(k)]
    g = [0.0] * k
    for row, t, w in zip(rows, targets, weights):
        if w == 0.0:
            continue
        for a in range(k):
            ra = row[free[a]]
            if ra == 0.0:
                continue
            g[a] += w * ra * t
            for b in range(a, k):
                h[a][b] += w * ra * row[free[b]]
    for a in range(k):
        for b in range(a):
            h[a][b] = h[b][a]
    # KKT system of the equality-constrained least-squares subproblem.
    kkt = [[2.0 * h[i][j] for j in range(k)] + [1.0] for i in range(k)]
    kkt.append([1.0] * k + [0.0])
    rhs = [2.0 * g[i] for i in range(k)] + [1.0]
    sol = _solve_linear(kkt, rhs)
    if sol is None:
        # Singular (unidentifiable subproblem): tiny ridge regularization.
        for i in range(k):
            kkt[i][i] += 1e-9
        sol = _solve_linear(kkt, rhs)
    if sol is None:  # pragma: no cover - extremely degenerate fallback
        x = [0.0] * n
        for j in free:
            x[j] = 1.0 / k
        return x
    x = [0.0] * n
    for a, j in enumerate(free):
        x[j] = sol[a]
    return x


def _gradient(
    rows: list[list[float]],
    targets: list[float],
    weights: list[float],
    x: list[float],
) -> list[float]:
    n = len(x)
    grad = [0.0] * n
    for row, t, w in zip(rows, targets, weights):
        if w == 0.0:
            continue
        r = 0.0
        for j in range(n):
            if row[j]:
                r += row[j] * x[j]
        r = 2.0 * w * (r - t)
        if r:
            for j in range(n):
                if row[j]:
                    grad[j] += r * row[j]
    return grad


# ---------------------------------------------------------------------------
# public solver API
# ---------------------------------------------------------------------------

def solve(
    rows: list[list[float]],
    targets: list[float],
    weights: list[float],
    n: int,
) -> list[float]:
    """One minimizer of the constrained weighted least-squares problem.

    ``rows[i]`` has length ``n``; ``targets[i]`` and ``weights[i]`` are the
    reported probability and the model weight of observation ``i``.
    """
    if n <= 0:
        raise ValueError("need at least one leaf")
    if n == 1:
        return [1.0]
    y = _eq_ls(rows, targets, weights, list(range(n)), n)
    if all(v >= -_KKT_TOL for v in y):
        return [max(v, 0.0) for v in y]

    x = [1.0 / n] * n  # feasible starting point
    active: set[int] = set()  # variables fixed at zero
    for _ in range(_MAX_ITER):
        free = [j for j in range(n) if j not in active]
        y = _eq_ls(rows, targets, weights, free, n)
        if all(y[j] >= -_KKT_TOL for j in free):
            x = [max(v, 0.0) for v in y]
            grad = _gradient(rows, targets, weights, x)
            lam = sum(grad[j] for j in free) / len(free)
            release = None
            for j in sorted(active):
                if grad[j] < lam - _KKT_TOL and (release is None or grad[j] < grad[release]):
                    release = j
            if release is None:
                return x
            active.discard(release)
        else:
            # Move towards the infeasible subproblem solution as far as the
            # non-negativity bounds allow; block the first variables hitting 0.
            alpha = 1.0
            blockers: list[int] = []
            for j in free:
                if y[j] < 0.0 and x[j] >= 0.0:
                    denom = x[j] - y[j]
                    if denom <= 0.0:
                        continue
                    t = x[j] / denom
                    if t < alpha - _TOL:
                        alpha = t
                        blockers = [j]
                    elif abs(t - alpha) <= _TOL and j not in blockers:
                        blockers.append(j)
            x = [x[j] + alpha * (y[j] - x[j]) for j in range(n)]
            for j in range(n):
                if x[j] < _TOL:
                    x[j] = 0.0
            for j in blockers:
                if x[j] <= _TOL:
                    active.add(j)
    raise RuntimeError("active-set method did not converge")  # pragma: no cover


def ranges(
    rows: list[list[float]],
    targets: list[float],
    weights: list[float],
    x_star: list[float],
    n: int,
) -> list[tuple[float, float]]:
    """Per-leaf (min, max) over the whole optimal solution set.

    The optimal set of the convex quadratic is
    ``{x >= 0 : sum(x) = 1, M x = M x*}`` with ``M = diag(sqrt(w)) A``;
    each bound is a small linear program.
    """
    scaled: list[list[float]] = []
    rhs: list[float] = []
    for row, w in zip(rows, weights):
        if w == 0.0:
            continue
        s = math.sqrt(w)
        scaled.append([s * v for v in row])
        rhs.append(s * sum(row[j] * x_star[j] for j in range(n)))
    a_eq = [[1.0] * n] + scaled
    b_eq = [1.0] + rhs
    out: list[tuple[float, float]] = []
    for j in range(n):
        cost = [1.0 if k == j else 0.0 for k in range(n)]
        lo = _simplex(cost, a_eq, b_eq)
        hi = -_simplex([-v for v in cost], a_eq, b_eq)
        lo = min(max(lo, 0.0), 1.0)
        hi = min(max(hi, 0.0), 1.0)
        if hi < lo:  # numerical noise guard
            lo, hi = hi, lo
        out.append((lo, hi))
    return out


# ---------------------------------------------------------------------------
# two-phase simplex (Bland's rule) for  min c.x  s.t.  A x = b, x >= 0
# ---------------------------------------------------------------------------

class _Infeasible(Exception):
    pass


class _Unbounded(Exception):
    pass


def _simplex(cost: list[float], a: list[list[float]], b: list[float], tol: float = 1e-9) -> float:
    m = len(a)
    n = len(cost)
    tab = [list(map(float, row)) for row in a]
    rhs = [float(v) for v in b]
    for i in range(m):
        if rhs[i] < 0.0:
            rhs[i] = -rhs[i]
            tab[i] = [-v for v in tab[i]]
    # Append one artificial variable per row; start from the artificial basis.
    basis: list[int] = []
    for i in range(m):
        tab[i] = tab[i] + [1.0 if k == i else 0.0 for k in range(m)] + [rhs[i]]
        basis.append(n + i)

    def reduced_costs(c: list[float]) -> list[float]:
        rc = list(c)
        for i in range(len(tab)):
            cb = c[basis[i]]
            if cb:
                for j in range(len(rc)):
                    rc[j] -= cb * tab[i][j]
        return rc

    def pivot(r: int, s: int) -> None:
        pv = tab[r][s]
        tab[r] = [v / pv for v in tab[r]]
        for i in range(len(tab)):
            if i != r:
                f = tab[i][s]
                if f:
                    tab[i] = [u - f * v for u, v in zip(tab[i], tab[r])]
        basis[r] = s

    def run(c: list[float]) -> None:
        rc = reduced_costs(c)
        while True:
            s = -1
            for j in range(len(rc)):
                if rc[j] < -tol:
                    s = j
                    break
            if s < 0:
                return
            r = -1
            best = 0.0
            for i in range(len(tab)):
                if tab[i][s] > tol:
                    t = tab[i][-1] / tab[i][s]
                    if r < 0 or t < best - tol or (
                        abs(t - best) <= tol and basis[i] < basis[r]
                    ):
                        best = t
                        r = i
            if r < 0:
                raise _Unbounded("LP unexpectedly unbounded")
            f = rc[s]
            pivot(r, s)
            rc = [u - f * v for u, v in zip(rc, tab[r])]
            rc[s] = 0.0

    # Phase 1: minimize the sum of artificial variables.
    run([0.0] * n + [1.0] * m)
    obj1 = sum(tab[i][-1] for i in range(len(tab)) if basis[i] >= n)
    if obj1 > 1e-7:
        raise _Infeasible("LP unexpectedly infeasible")
    # Drive remaining artificial basics out; drop redundant rows.
    keep: list[int] = []
    for i in range(len(tab)):
        if basis[i] >= n:
            pivoted = False
            for j in range(n):
                if abs(tab[i][j]) > tol:
                    pivot(i, j)
                    pivoted = True
                    break
            if not pivoted:
                continue  # redundant constraint row
        keep.append(i)
    tab[:] = [tab[i] for i in keep]
    basis[:] = [basis[i] for i in keep]
    # Strip the artificial columns.
    tab[:] = [row[:n] + [row[-1]] for row in tab]

    # Phase 2: the actual objective.
    run(list(cost))
    return sum(cost[basis[i]] * tab[i][-1] for i in range(len(tab)))
