"""Independent brute-force oracle for the rounding problem.

Enumerates every binary choice for non-integer cells and checks the exact
same semantics as the operator (cell adjacency, fixed / adjacent row and
column totals, locks).  Selects the minimum total absolute error and then the
lexicographically smallest free-bit vector in primary-key scan order.

This module is test-only infrastructure and is not part of the package.
"""

from fractions import Fraction
from itertools import product

from cents_rounding.core import to_fraction


def _canonical(keys, explicit):
    if explicit is not None:
        return tuple(explicit)
    try:
        return tuple(sorted(keys))
    except TypeError:
        return tuple(sorted(keys, key=lambda k: (type(k).__name__, str(k))))


def brute_force_best(
    matrix,
    row_keys=None,
    col_keys=None,
    *,
    fixed_row_totals=None,
    fixed_col_totals=None,
    locked=None,
    row_order=None,
    col_order=None,
):
    if isinstance(matrix, dict):
        r_universe = list(row_keys) if row_keys is not None else list(matrix.keys())
        if col_keys is not None:
            c_universe = list(col_keys)
        else:
            c_universe = sorted({c for row in matrix.values() for c in row})
        mat = matrix
    else:
        assert row_keys is not None and col_keys is not None
        r_universe = list(row_keys)
        c_universe = list(col_keys)
        mat = {r: {c: v for c, v in zip(c_universe, row)}
               for r, row in zip(r_universe, matrix)}

    R = _canonical(r_universe, row_order)
    C = _canonical(c_universe, col_order)
    nR, nC = len(R), len(C)

    A = [[to_fraction(mat[r][c]) for c in C] for r in R]
    lo = [[a.numerator // a.denominator for a in row] for row in A]
    is_int = [[A[i][j].denominator == 1 for j in range(nC)] for i in range(nR)]

    fixed_rows = dict(fixed_row_totals or {})
    fixed_cols = dict(fixed_col_totals or {})

    # Normalize locks to {(i, j): locked_cents}.
    lock_values: dict[tuple[int, int], int] = {}
    if locked:
        for key, val in locked.items():
            if isinstance(key, tuple) and len(key) == 2:
                r, c = key
                entries = [(r, c, val)]
            else:
                entries = [(key, c, lv) for c, lv in val.items()]
            for r, c, lv_raw in entries:
                i, j = R.index(r), C.index(c)
                lv = lv_raw if isinstance(lv_raw, int) else to_fraction(lv_raw).numerator
                lock_values[(i, j)] = lv

    lock_z: dict[tuple[int, int], int] = {}
    for (i, j), lv in lock_values.items():
        if is_int[i][j]:
            if lv != lo[i][j]:
                return None  # lock contradicts the unique integral cell value
        else:
            z = lv - lo[i][j]
            if z not in (0, 1):
                return None  # lock value is not an adjacent integer
            lock_z[(i, j)] = z

    var_cells = [(i, j) for i in range(nR) for j in range(nC) if not is_int[i][j]]
    free_cells = [(i, j) for (i, j) in var_cells if (i, j) not in lock_z]

    # Quick local impossibility for finalized totals outside the envelope.
    for i, r in enumerate(R):
        if r in fixed_rows:
            L = sum(lo[i])
            m = sum(0 if is_int[i][j] else 1 for j in range(nC))
            if not (L <= fixed_rows[r] <= L + m):
                return None
    for j, c in enumerate(C):
        if c in fixed_cols:
            L = sum(lo[i][j] for i in range(nR))
            m = sum(0 if is_int[i][j] else 1 for i in range(nR))
            if not (L <= fixed_cols[c] <= L + m):
                return None

    best_key = None
    best = None
    for bits in product((0, 1), repeat=len(var_cells)):
        b = {cell: bit for cell, bit in zip(var_cells, bits)}
        if any(b[cell] != z for cell, z in lock_z.items()):
            continue
        x = [
            [lo[i][j] + (b[(i, j)] if not is_int[i][j] else 0)
             for j in range(nC)]
            for i in range(nR)
        ]

        ok = True
        for i, r in enumerate(R):
            total = sum(x[i])
            if r in fixed_rows:
                if total != fixed_rows[r]:
                    ok = False
                    break
            else:
                exact = sum(A[i])
                qlo = exact.numerator // exact.denominator
                qhi = qlo if exact.denominator == 1 else qlo + 1
                if total not in (qlo, qhi):
                    ok = False
                    break
        if not ok:
            continue
        for j, c in enumerate(C):
            total = sum(x[i][j] for i in range(nR))
            if c in fixed_cols:
                if total != fixed_cols[c]:
                    ok = False
                    break
            else:
                exact = sum(A[i][j] for i in range(nR))
                qlo = exact.numerator // exact.denominator
                qhi = qlo if exact.denominator == 1 else qlo + 1
                if total not in (qlo, qhi):
                    ok = False
                    break
        if not ok:
            continue

        err = sum(abs(Fraction(x[i][j]) - A[i][j])
                  for i in range(nR) for j in range(nC))
        lex = tuple(b[cell] for cell in free_cells)
        key = (err, lex)
        if best_key is None or key < best_key:
            best_key = key
            best = (tuple(tuple(row) for row in x), err, lex)

    return best
