"""A small, dependency-free integer constraint solver.

The reconciliation problem is a system of linear constraints over integer
variables with finite domains::

    lo_j <= sum_i c_ji * x_i <= hi_j

Every coefficient is small (in this package, always +1 or -1 for the models
built in :mod:`evidence_recon.analysis`).  The solver offers three services:

* ``propagate``  -- bounds consistency for all constraints;
* ``feasible``   -- a complete decision procedure (propagation + search);
* ``optimize``   -- the exact minimum / maximum of a linear expression over
  the feasible set (branch and bound).

Domains are represented as tuples of disjoint inclusive integer segments so
that non-convex allowed ranges (e.g. a scale whose bias is "either near zero
or clearly offset") are handled without loss.

All arithmetic is exact integer arithmetic; no floating point is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Segments = Tuple[Tuple[int, int], ...]


class SolverLimit(RuntimeError):
    """Raised if the search exceeds its node budget.

    Such an exception means "the solver gave up", never "no solution".  The
    public analysis layer reports it faithfully instead of claiming a result.
    """


def ceil_div(a: int, b: int) -> int:
    """Smallest integer >= a/b, for any non-zero integer b."""
    return -((-a) // b)


def floor_div(a: int, b: int) -> int:
    """Largest integer <= a/b, for any non-zero integer b (Python floor)."""
    return a // b


def normalize(segments: Iterable[Tuple[int, int]]) -> Segments:
    """Sort, drop empty segments and merge touching/overlapping ones."""
    cleaned = sorted((int(lo), int(hi)) for lo, hi in segments if lo <= hi)
    merged: List[Tuple[int, int]] = []
    for lo, hi in cleaned:
        if merged and lo <= merged[-1][1] + 1:
            if hi > merged[-1][1]:
                merged[-1] = (merged[-1][0], hi)
        else:
            merged.append((lo, hi))
    return tuple(merged)


def restrict(segments: Segments, lo: int, hi: int) -> Segments:
    """Intersect a segment set with the inclusive interval ``[lo, hi]``."""
    return normalize(
        (max(a, lo), min(b, hi)) for a, b in segments if max(a, lo) <= min(b, hi)
    )


def domain_lo(segments: Segments) -> int:
    return segments[0][0]


def domain_hi(segments: Segments) -> int:
    return segments[-1][1]


def domain_size(segments: Segments) -> int:
    return sum(hi - lo + 1 for lo, hi in segments)


def is_singleton(segments: Segments) -> bool:
    return len(segments) == 1 and segments[0][0] == segments[0][1]


@dataclass(frozen=True)
class Constraint:
    """``lo <= sum(coeff * var) <= hi`` over integer variables."""

    terms: Tuple[Tuple[str, int], ...]
    lo: int
    hi: int

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            raise ValueError(f"constraint has empty range [{self.lo}, {self.hi}]")
        seen = set()
        for name, coeff in self.terms:
            if not name:
                raise ValueError("constraint term needs a variable name")
            if coeff == 0:
                raise ValueError(f"constraint term {name!r} has zero coefficient")
            if name in seen:
                raise ValueError(f"constraint lists variable {name!r} twice")
            seen.add(name)

    @property
    def variables(self) -> Tuple[str, ...]:
        return tuple(name for name, _ in self.terms)


Domains = Dict[str, Segments]


def reduce_symmetry(domains: Domains, constraints: Sequence[Constraint],
                    expr: Optional[Dict[str, int]]):
    """Collapse interchangeable variables to shrink the search.

    Many variables in a reconciliation model are *indistinguishable*: they
    occur with the same coefficient in exactly the same constraints, have the
    same domain and the same objective coefficient.  Evidence items that stay
    inside a box for the whole chain are the typical case.  Such a group can
    be replaced, with no loss of solutions, by a single variable equal to the
    **sum** of the group; its domain is the sum of the members' domains.

    Only groups whose members each have a single contiguous domain are merged,
    which is always the case for the unknowns built in this package.

    Returns ``(domains, constraints, expr, groups)`` where ``groups`` maps
    each representative name to the list of member names it replaced.
    """
    names = sorted(domains)
    if not names:
        return domains, list(constraints), expr, {}

    # coefficient signature per variable
    coeffs: Dict[str, Dict[int, int]] = {name: {} for name in names}
    for ci, con in enumerate(constraints):
        for name, coeff in con.terms:
            coeffs[name][ci] = coeff
    expr = expr or {}

    buckets: Dict[tuple, List[str]] = {}
    for name in names:
        segs = domains[name]
        if len(segs) != 1:
            continue
        sig = (
            tuple(sorted(coeffs[name].items())),
            segs[0],
            expr.get(name, 0),
        )
        buckets.setdefault(sig, []).append(name)

    groups: Dict[str, List[str]] = {}
    replace: Dict[str, str] = {}
    new_domains: Domains = {}
    for name in names:
        segs = domains[name]
        if len(segs) != 1:
            new_domains[name] = segs
    for sig, members in buckets.items():
        rep = members[0]
        if len(members) == 1:
            new_domains[rep] = domains[rep]
            continue
        lo, hi = sig[1]
        new_domains[rep] = ((len(members) * lo, len(members) * hi),)
        groups[rep] = list(members)
        for member in members:
            replace[member] = rep

    def rewrite(terms):
        # Two variables are only merged when they carry identical coefficients
        # in every constraint (and the same objective coefficient), so in any
        # constraint either all members of a group occur -- with the same
        # coefficient c -- or none do.  The merged representative stands for
        # the *sum* of the members, so its coefficient stays c.
        acc: Dict[str, int] = {}
        for name, coeff in terms:
            target = replace.get(name, name)
            acc[target] = coeff
        return tuple(acc.items())

    new_constraints = [
        Constraint(terms=rewrite(con.terms), lo=con.lo, hi=con.hi)
        for con in constraints
    ]
    new_expr = rewrite(tuple(expr.items()))
    new_expr_dict = {n: c for n, c in new_expr} if new_expr else None
    return new_domains, new_constraints, new_expr_dict, groups


def expand_assignment(assignment: Dict[str, int], groups: Dict[str, List[str]],
                      domains: Domains) -> Dict[str, int]:
    """Turn a merged assignment back into member-level values."""
    out = dict(assignment)
    for rep, members in groups.items():
        if rep not in assignment:
            continue
        total = assignment[rep]
        members_dom = domains.get(members[0])
        if not members_dom or len(members_dom) != 1:
            continue
        lo, hi = members_dom[0]
        remaining = total - len(members) * lo
        for member in members:
            take = min(hi - lo, remaining)
            out[member] = lo + take
            remaining -= take
    return out


def _sum_bounds(terms, domains) -> Tuple[int, int]:
    smin = 0
    smax = 0
    for name, coeff in terms:
        segs = domains[name]
        lo = segs[0][0]
        hi = segs[-1][1]
        if coeff > 0:
            smin += coeff * lo
            smax += coeff * hi
        else:
            smin += coeff * hi
            smax += coeff * lo
    return smin, smax


def propagate(domains: Domains, constraints: Sequence[Constraint]) -> bool:
    """Tighten ``domains`` in place; return ``False`` on a proven conflict."""
    while True:
        changed = False
        for con in constraints:
            smin, smax = _sum_bounds(con.terms, domains)
            if smin > con.hi or smax < con.lo:
                return False
            for name, coeff in con.terms:
                segs = domains[name]
                lo = segs[0][0]
                hi = segs[-1][1]
                if coeff > 0:
                    contrib_min = coeff * lo
                    contrib_max = coeff * hi
                else:
                    contrib_min = coeff * hi
                    contrib_max = coeff * lo
                other_min = smin - contrib_min
                other_max = smax - contrib_max
                # Need con.lo <= coeff*v + [other_min, other_max] <= con.hi
                a = con.lo - other_max          # coeff*v >= a
                b = con.hi - other_min          # coeff*v <= b
                if coeff > 0:
                    vmin = ceil_div(a, coeff)
                    vmax = floor_div(b, coeff)
                else:
                    vmin = ceil_div(b, coeff)
                    vmax = floor_div(a, coeff)
                new_segs = restrict(segs, vmin, vmax)
                if not new_segs:
                    return False
                if new_segs != segs:
                    domains[name] = new_segs
                    changed = True
                    break
            if changed:
                break
        if not changed:
            return True


def _active_variables(domains: Domains, constraints: Sequence[Constraint],
                      expr: Optional[Dict[str, int]]) -> List[str]:
    active = set()
    for con in constraints:
        active.update(name for name, _ in con.terms)
    if expr:
        active.update(expr)
    return sorted(name for name in active if name in domains)


def _pick_variable(domains: Domains, active: Sequence[str]) -> Optional[str]:
    best = None
    best_size = None
    for name in active:
        segs = domains[name]
        if is_singleton(segs):
            continue
        size = domain_size(segs)
        if best is None or size < best_size or (size == best_size and name < best):
            best, best_size = name, size
    return best


def _split(domains: Domains, name: str) -> List[Domains]:
    segs = domains[name]
    lo = segs[0][0]
    hi = segs[-1][1]
    mid = (lo + hi) // 2
    out = []
    for a, b in ((lo, mid), (mid + 1, hi)):
        piece = restrict(segs, a, b)
        if piece:
            child = dict(domains)
            child[name] = piece
            out.append(child)
    return out


def _assign_singletons(domains: Domains, active: Sequence[str]) -> Dict[str, int]:
    return {name: domains[name][0][0] for name in active if is_singleton(domains[name])}


def solve(domains: Domains, constraints: Sequence[Constraint],
          expr: Optional[Dict[str, int]] = None,
          node_limit: int = 2_000_000) -> Optional[Dict[str, int]]:
    """Return one feasible complete assignment of the active variables.

    ``None`` means the constraints are unsatisfiable.  Inactive variables
    (not mentioned by any constraint or by ``expr``) are left unassigned;
    they are genuinely free.
    """
    red_domains, red_constraints, red_expr, groups = reduce_symmetry(
        domains, constraints, expr
    )
    working = {name: segs for name, segs in red_domains.items()}
    active = _active_variables(working, red_constraints, red_expr)
    nodes = [0]

    def recurse(doms: Domains) -> Optional[Dict[str, int]]:
        nodes[0] += 1
        if nodes[0] > node_limit:
            raise SolverLimit(
                f"integer search exceeded {node_limit} nodes; narrow the input"
            )
        if not propagate(doms, red_constraints):
            return None
        name = _pick_variable(doms, active)
        if name is None:
            return _assign_singletons(doms, active)
        for child in _split(doms, name):
            result = recurse(child)
            if result is not None:
                return result
        return None

    found = recurse(working)
    if found is None:
        return None
    return expand_assignment(found, groups, domains)


def is_feasible(domains: Domains, constraints: Sequence[Constraint],
                node_limit: int = 2_000_000) -> bool:
    return solve(domains, constraints, node_limit=node_limit) is not None


def _eval(domains: Domains, expr: Dict[str, int]) -> int:
    total = 0
    for name, coeff in expr.items():
        total += coeff * domains[name][0][0]
    return total


def optimize(domains: Domains, constraints: Sequence[Constraint],
             expr: Dict[str, int], maximize: bool,
             node_limit: int = 4_000_000) -> Optional[int]:
    """Exact optimum of ``sum(expr)`` over the feasible set (``None`` if empty)."""
    red_domains, red_constraints, red_expr, _groups = reduce_symmetry(
        domains, constraints, expr
    )
    assert red_expr is not None
    working = {name: segs for name, segs in red_domains.items()}
    active = _active_variables(working, red_constraints, red_expr)
    expr = red_expr
    constraints = red_constraints
    best: List[Optional[int]] = [None]
    nodes = [0]

    def expr_bounds(doms: Domains) -> Tuple[int, int]:
        lo_sum = 0
        hi_sum = 0
        for name, coeff in expr.items():
            if name not in doms:
                continue
            segs = doms[name]
            lo = segs[0][0]
            hi = segs[-1][1]
            if coeff > 0:
                lo_sum += coeff * lo
                hi_sum += coeff * hi
            else:
                lo_sum += coeff * hi
                hi_sum += coeff * lo
        return lo_sum, hi_sum

    def recurse(doms: Domains) -> None:
        nodes[0] += 1
        if nodes[0] > node_limit:
            raise SolverLimit(
                f"optimisation exceeded {node_limit} nodes; narrow the input"
            )
        if not propagate(doms, constraints):
            return
        e_lo, e_hi = expr_bounds(doms)
        if best[0] is not None:
            if maximize and e_hi <= best[0]:
                return
            if not maximize and e_lo >= best[0]:
                return
        name = _pick_variable(doms, active)
        if name is None:
            value = _eval(doms, expr)
            if best[0] is None:
                best[0] = value
            elif maximize and value > best[0]:
                best[0] = value
            elif not maximize and value < best[0]:
                best[0] = value
            return
        # Visit the more promising half first.
        children = _split(doms, name)
        if not maximize:
            children = list(reversed(children))
        for child in children:
            recurse(child)

    recurse(working)
    return best[0]


def value_range(domains: Domains, constraints: Sequence[Constraint],
                expr: Dict[str, int],
                node_limit: int = 4_000_000) -> Optional[Tuple[int, int]]:
    """Exact ``(min, max)`` of ``sum(expr)`` over the feasible set."""
    lo = optimize(domains, constraints, expr, maximize=False, node_limit=node_limit)
    if lo is None:
        return None
    hi = optimize(domains, constraints, expr, maximize=True, node_limit=node_limit)
    assert hi is not None
    return (lo, hi)
