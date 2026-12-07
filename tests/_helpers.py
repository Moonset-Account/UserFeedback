"""Shared helpers: synthetic data and a plain-Python reference model."""

import random

# Column name -> signed width, used by the reference model.
_WIDTHS = {}


def register_widths(schema):
    for name, width in schema:
        _WIDTHS[name] = width


def in_width(value, width):
    return -(1 << (width - 1)) <= value <= (1 << (width - 1)) - 1


def ref_add(rows, target, delta, selected_idx, policy):
    """Reference update on plain Python ints.

    Returns ``(new_rows, updated, nullified, overflow_count)``.  With the
    rollback policy any overflow aborts the whole statement.
    """

    width = _WIDTHS[target]
    overflow = [
        i
        for i in selected_idx
        if rows[i][target] is not None and not in_width(rows[i][target] + delta, width)
    ]
    if policy == "rollback" and overflow:
        return [dict(r) for r in rows], 0, 0, len(overflow)

    new_rows = [dict(r) for r in rows]
    updated = nullified = 0
    for i in selected_idx:
        v = new_rows[i][target]
        if v is None:
            continue
        r = v + delta
        if not in_width(r, width):
            if policy == "nullify":
                new_rows[i][target] = None
                nullified += 1
            continue
        new_rows[i][target] = r
        updated += 1
    return new_rows, updated, nullified, len(overflow)


def ref_select(rows, predicate):
    """Indices of rows matching the predicate on the given snapshot."""

    out = []
    for i, row in enumerate(rows):
        if not predicate.terms:
            out.append(i)
            continue
        matched = []
        for term in predicate.terms:
            v = row[term.column]
            if v is None:
                matched.append(False)
                continue
            ok = True
            if term.low is not None and v < term.low:
                ok = False
            if term.high is not None and v > term.high:
                ok = False
            matched.append(ok)
        if predicate.combinator == "all":
            ok = all(matched)
        else:
            ok = any(matched)
        if ok:
            out.append(i)
    return out


def ref_group_sum(rows, value_column, group_column):
    sums = {}
    counts = {}
    for row in rows:
        key = row[group_column]
        if key is None:
            continue
        counts.setdefault(key, 0)
        if row[value_column] is not None:
            sums[key] = sums.get(key, 0) + row[value_column]
            counts[key] += 1
    return {k: (sums[k] if c > 0 else None) for k, c in counts.items()}


def random_rows(n, columns, seed=1234, null_column=None, null_every=0):
    """Build synthetic rows spanning several 64-row blocks."""

    rng = random.Random(seed)
    rows = []
    for i in range(n):
        row = {}
        for name, width in columns:
            lo = -(1 << (width - 1))
            hi = (1 << (width - 1)) - 1
            row[name] = rng.randint(lo, hi)
        if null_column and null_every and i % null_every == 0:
            row[null_column] = None
        rows.append(row)
    return rows
