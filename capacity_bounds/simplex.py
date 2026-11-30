"""Exact rational linear programming: two-phase simplex with Bland's rule.

Everything is computed with :class:`fractions.Fraction`, so optimal values
and optimal vertices are exact — no floating-point tolerances anywhere.
"""
from __future__ import annotations

from fractions import Fraction

OPTIMAL = "optimal"
INFEASIBLE = "infeasible"
UNBOUNDED = "unbounded"


def maximize(c, A, b):
    """Maximize ``c·x`` subject to ``A·x <= b`` and ``x >= 0``, exactly.

    Returns ``(status, value, x)`` where ``status`` is one of ``OPTIMAL``,
    ``INFEASIBLE``, ``UNBOUNDED``.  ``value`` is the optimal objective as a
    :class:`Fraction` and ``x`` the list of original-variable values (both
    only when ``status == OPTIMAL``; otherwise they are ``None``).
    """
    c = [Fraction(v) for v in c]
    A = [[Fraction(v) for v in row] for row in A]
    b = [Fraction(v) for v in b]
    n = len(c)
    m = len(A)
    if len(b) != m:
        raise ValueError("A and b size mismatch")
    if any(len(row) != n for row in A):
        raise ValueError("constraint row width mismatch")

    ncols = n + m + 1  # original variables + slacks + one artificial
    art = n + m        # column of the artificial variable
    rhs = ncols        # right-hand-side column
    # Rows 0..m-1 are constraints, row m is the objective row.  The
    # objective row stores negated reduced costs and its rhs cell stores
    # the current objective value.
    T = [[Fraction(0)] * (ncols + 1) for _ in range(m + 1)]
    obj = m
    for i in range(m):
        for j in range(n):
            T[i][j] = A[i][j]
        T[i][n + i] = Fraction(1)
        T[i][art] = Fraction(-1)
        T[i][rhs] = b[i]
    basis = [n + i for i in range(m)]

    def pivot(row, col):
        prow = T[row]
        pv = prow[col]
        if pv != 1:
            prow = [v / pv for v in prow]
            T[row] = prow
        for i in range(m + 1):
            if i == row:
                continue
            factor = T[i][col]
            if factor:
                T[i] = [a - factor * p for a, p in zip(T[i], prow)]
        basis[row] = col

    def run_simplex():
        # Bland's rule (lowest-index entering / leaving) terminates always.
        # The artificial column is never allowed to (re-)enter the basis.
        while True:
            orow = T[obj]
            entering = -1
            for j in range(ncols):
                if j != art and orow[j] < 0:
                    entering = j
                    break
            if entering < 0:
                return OPTIMAL
            leaving = -1
            best_ratio = None
            best_var = None
            for i in range(m):
                coeff = T[i][entering]
                if coeff > 0:
                    ratio = T[i][rhs] / coeff
                    if (
                        best_ratio is None
                        or ratio < best_ratio
                        or (ratio == best_ratio and basis[i] < best_var)
                    ):
                        best_ratio = ratio
                        best_var = basis[i]
                        leaving = i
            if leaving < 0:
                return UNBOUNDED
            pivot(leaving, entering)

    def set_objective(coeffs):
        for j in range(ncols + 1):
            T[obj][j] = Fraction(0)
        for j, v in enumerate(coeffs):
            T[obj][j] = -v
        # Re-express the objective through the current nonbasic variables.
        for i in range(m):
            coeff = T[obj][basis[i]]
            if coeff:
                T[obj] = [a_ - coeff * r_ for a_, r_ in zip(T[obj], T[i])]

    def extract():
        x = [Fraction(0)] * n
        for i in range(m):
            if basis[i] < n:
                x[basis[i]] = T[i][rhs]
        return T[obj][rhs], x

    # Phase 1: if the slack basis is infeasible, pivot the artificial
    # variable in at the most violated row and minimize it away.
    k = -1
    for i in range(m):
        if b[i] < 0 and (k < 0 or b[i] < b[k]):
            k = i
    if k >= 0:
        T[obj][art] = Fraction(1)  # maximize -x_art
        pivot(k, art)
        run_simplex()
        if T[obj][rhs] != 0:
            return INFEASIBLE, None, None
        if art in basis:
            # Degenerate: drive the artificial variable out of the basis.
            row = basis.index(art)
            col = -1
            for j in range(ncols):
                if j != art and T[row][j] != 0:
                    col = j
                    break
            if col >= 0:
                pivot(row, col)
            # Otherwise the row is "x_art = 0" with all other coefficients
            # zero: it is inert (rhs 0, never a leaving candidate), keep it.

    # Phase 2: optimize the real objective from the feasible basis.
    set_objective(c)
    status = run_simplex()
    if status != OPTIMAL:
        return status, None, None
    value, x = extract()
    return OPTIMAL, value, x
