"""Independent dense reference used by the tests.

Everything here deliberately recomputes the answer from the definition of the
query (enumerate assignments, multiply, sum) instead of reusing engine internals
such as joins or state transitions.  Test inputs use integer coefficients so
the arithmetic is exact.
"""

import itertools


def dense_value(factors, assignment):
    """Product of all factor values at an assignment (missing entry is 0)."""

    product = 1
    for factor in factors:
        product *= factor.entries.get(tuple(assignment[v] for v in factor.scope), 0)
    return product


def _factor_list(factors):
    try:
        values = list(factors.values())
    except AttributeError:
        values = list(factors)
    return values


def reference_table(domains, factors, keep):
    """Dense table of ``sum_{free} product(factors)`` restricted to ``keep``.

    ``factors`` is an iterable or mapping of :class:`elimplanner.Factor`.  The
    returned dict only contains non-zero values and its keys are tuples in
    ``keep`` order.
    """

    factors = _factor_list(factors)
    keep = list(keep)
    used = [v for v in domains if any(v in f.scope for f in factors)]
    free = [v for v in used if v not in keep]
    table = {}
    for qvals in itertools.product(*[domains[v] for v in keep]):
        total = 0
        for fvals in itertools.product(*[domains[v] for v in free]):
            assignment = dict(zip(keep, qvals))
            assignment.update(zip(free, fvals))
            total += dense_value(factors, assignment)
        if total != 0:
            table[qvals] = total
    return table
