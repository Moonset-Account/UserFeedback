"""Exact optimizers for the line configuration problem.

The main solver is a forward dynamic program over frequency-ordered carriers.
A DP bucket is keyed by the tier chosen for the last processed carrier (this
is the only information needed to check the adjacency difference when the
next carrier is added).  Inside each bucket we keep *Pareto labels* of the
partial assignments: each label records

* accumulated bits (to maximize),
* accumulated total power (a budget dimension and a tie-break),
* per-band accumulated power (one budget dimension per band),
* the full tier prefix (needed for the lexicographic tie-break and for
  reconstruction).

Pruning is exact for the stated hierarchical objective
``(max bits, min power, lex-min level vector)``:

* a label is discarded when another label in the same bucket uses no more
  power in every resource dimension and has strictly more bits, or the same
  bits and strictly less total power; any continuation feasible for the
  discarded label is also feasible for the dominating label and cannot make
  the discarded label part of the hierarchical optimum;
* labels with identical scalar state collapse to the lexicographically
  smallest prefix, because future feasibility depends only on the last tier
  and the remaining resources;
* pure trade-off labels (more bits but more power in some dimension) are
  retained.

A small brute-force enumerator is provided as an independent oracle for
tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Iterator

from .model import ConfigError, ConfigProblem, Solution


@dataclass(frozen=True)
class Label:
    """A partial DP assignment after processing a prefix of carriers."""

    bits: int
    power: object  # numeric accumulated total power
    band_power: tuple[object, ...]
    vec: tuple[int, ...]


def _zero_like(value: object) -> object:
    return type(value)(0) if isinstance(value, int) and not isinstance(value, bool) else 0


def _dominates(
    m: Label, l: Label, band_dims: tuple[int, ...] | None = None
) -> bool:
    """Return True if ``m`` makes ``l`` unable to attain the tie-break optimum.

    Requires resource dominance in every *relevant* budget dimension plus a
    strict improvement in one of the first two objective coordinates.  When
    ``band_dims`` is given only those band-usage coordinates are compared;
    bands whose carriers are all already processed cannot receive any future
    power and therefore do not affect continuation feasibility.  Equal scalar
    states are already collapsed before this routine runs.
    """
    if m.power > l.power:
        return False
    if band_dims is None:
        band_dims = range(len(m.band_power))  # type: ignore[assignment]
    for k in band_dims:
        if m.band_power[k] > l.band_power[k]:
            return False
    if m.bits > l.bits:
        return True
    if m.bits == l.bits and m.power < l.power:
        return True
    return False


def _prune_bucket(
    labels: list[Label], band_dims: tuple[int, ...] = ()
) -> list[Label]:
    """Remove labels that cannot win the hierarchical objective.

    The exact scalar state ``(bits, power, band_power)`` collapses to the
    lexicographically smallest prefix (future possibilities depend only on
    the last tier — the bucket key — and the remaining resources).  The
    remaining labels are filtered with a best-first incremental Pareto sweep
    using :func:`_dominates`.  Sorting by ``(-bits, power, band...)`` guarantees
    that every safe-dominator of a label is visited before it, and dominance
    is transitive, so checking only the retained frontier is complete.
    """
    best_by_state: dict[tuple, Label] = {}
    for lab in labels:
        state = (lab.bits, lab.power, lab.band_power)
        incumbent = best_by_state.get(state)
        if incumbent is None or lab.vec < incumbent.vec:
            best_by_state[state] = lab
    unique = list(best_by_state.values())
    if len(unique) <= 1:
        return unique

    unique.sort(key=lambda l: (-l.bits, l.power, l.band_power, l.vec))

    kept: list[Label] = []
    for lab in unique:
        for other in kept:
            if _dominates(other, lab, band_dims):
                break
        else:
            kept.append(lab)

    # Deterministic order makes the DP reproducible.
    kept.sort(key=lambda l: (-l.bits, l.power, l.vec))
    return kept


def solve_pareto(problem: ConfigProblem, *, keep_all: bool = False) -> Solution:
    """Solve ``problem`` to proven optimality with the Pareto-label DP.

    This backend is numeric-agnostic (arbitrary real power values) and is the
    reference implementation used to cross-check the sparse integer backend.

    Parameters
    ----------
    keep_all:
        If ``True``, skip Pareto pruning (only useful for diagnostics /
        tiny instances; the enumeration is still finite).
    """
    n = problem.n
    nb = len(problem.bands)
    budget = problem.total_power
    d_max = problem.max_level_diff
    membership = problem.carrier_band_membership

    zero_power = 0
    dp: dict[int | None, list[Label]] = {
        None: [Label(bits=0, power=zero_power, band_power=(0,) * nb, vec=())]
    }

    # For each layer i (carriers 0..i processed), the band-usage dimensions
    # that future carriers (positions > i) can still increase.  Completed
    # bands need no longer participate in dominance pruning.
    relevant_bands_after: list[tuple[int, ...]] = []
    for i in range(n):
        dims = tuple(
            bk
            for bk, idxs in enumerate(problem.band_indices)
            if any(j > i for j in idxs)
        )
        relevant_bands_after.append(dims)

    for i, carrier in enumerate(problem.carriers):
        table = carrier.table
        masked = carrier.masked
        edge_from_prev_active = i > 0 and (i - 1, i) in problem.active_edges
        choices: tuple[int, ...] = (0,) if masked else table.levels
        band_ids = membership[i]

        next_dp: dict[int, list[Label]] = {}
        for prev_level, labels in dp.items():
            for lab in labels:
                for level in choices:
                    if edge_from_prev_active and abs(level - prev_level) > d_max:  # type: ignore[operator]
                        continue
                    p = table.power(level)
                    new_power = lab.power + p  # type: ignore[operator]
                    if new_power > budget:
                        continue
                    new_band = list(lab.band_power)
                    for bk in band_ids:
                        new_band[bk] = new_band[bk] + p  # type: ignore[operator]
                    new_band_tuple = tuple(new_band)
                    if any(
                        new_band_tuple[k] > problem.bands[k].power_limit
                        for k in range(nb)
                    ):
                        continue
                    candidate = Label(
                        bits=lab.bits + level,
                        power=new_power,
                        band_power=new_band_tuple,
                        vec=lab.vec + (level,),
                    )
                    bucket = next_dp.setdefault(level, [])
                    bucket.append(candidate)

        if keep_all:
            dp = {lv: labs for lv, labs in next_dp.items()}
        else:
            dims = relevant_bands_after[i]
            dp = {lv: _prune_bucket(labs, dims) for lv, labs in next_dp.items()}
        if not dp:
            # With tier 0 at zero power this cannot happen for valid budgets.
            return Solution(
                levels=(0,) * n,
                bits=0,
                power=0,
                band_powers=(0,) * nb,
                status="infeasible",
                method="exact-pareto-dp",
                notes=("no feasible assignment found",),
            )

    best_key = None
    best_label: Label | None = None
    for labels in dp.values():
        for lab in labels:
            key = (-lab.bits, lab.power, lab.vec)
            if best_key is None or key < best_key:
                best_key = key
                best_label = lab

    assert best_label is not None
    return Solution(
        levels=best_label.vec,
        bits=best_label.bits,
        power=best_label.power,
        band_powers=best_label.band_power,
        status="optimal",
        method="exact-pareto-dp",
    )


def _is_integral_number(value: object) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value.is_integer()
    return False


def problem_is_integral(problem: ConfigProblem) -> bool:
    """True when every power datum and budget is an integral number.

    Integral data lets the sparse resource-state DP use exact integer sums and
    merge states by their full resource key without any Pareto skyline.
    """
    if not _is_integral_number(problem.total_power):
        return False
    for band in problem.bands:
        if not _is_integral_number(band.power_limit):
            return False
    for carrier in problem.carriers:
        for pw in carrier.table.powers:
            if not _is_integral_number(pw):
                return False
    return True


def solve_sparse(problem: ConfigProblem) -> Solution:
    """Exact sparse resource-state DP (fast path for integral measured tables).

    State key after processing a prefix is ``(last_level, total_power,
    band_power_tuple)``.  For each exact resource state only the best prefix is
    retained: maximum accumulated bits, ties resolved by the lexicographically
    smallest tier vector.  Merging on the full resource key is exact because
    two prefixes with the same last tier and the same remaining capacities have
    identical feasible continuations.  The global hierarchical tie-break is
    applied when scanning terminal states.
    """
    n = problem.n
    nb = len(problem.bands)
    budget = problem.total_power
    d_max = problem.max_level_diff
    membership = problem.carrier_band_membership

    # key = (last_level, power, band_power_tuple) -> Label
    dp: dict[tuple, Label] = {
        (None, 0, (0,) * nb): Label(bits=0, power=0, band_power=(0,) * nb, vec=())
    }

    for i, carrier in enumerate(problem.carriers):
        table = carrier.table
        masked = carrier.masked
        edge_active = i > 0 and (i - 1, i) in problem.active_edges
        choices: tuple[int, ...] = (0,) if masked else table.levels
        band_ids = membership[i]
        ndp: dict[tuple, Label] = {}

        for (prev_level, used_power, used_band), lab in dp.items():
            for level in choices:
                if edge_active and abs(level - prev_level) > d_max:  # type: ignore[operator]
                    continue
                p = table.power(level)
                new_power = used_power + p
                if new_power > budget:
                    continue
                new_band_list = list(used_band)
                for bk in band_ids:
                    new_band_list[bk] += p
                new_band = tuple(new_band_list)
                if any(new_band[k] > problem.bands[k].power_limit for k in range(nb)):
                    continue
                new_key = (level, new_power, new_band)
                new_label = Label(
                    bits=lab.bits + level,
                    power=new_power,
                    band_power=new_band,
                    vec=lab.vec + (level,),
                )
                incumbent = ndp.get(new_key)
                if incumbent is None or _prefix_better(new_label, incumbent):
                    ndp[new_key] = new_label
        dp = ndp
        if not dp:
            return Solution(
                levels=(0,) * n,
                bits=0,
                power=0,
                band_powers=(0,) * nb,
                status="infeasible",
                method="exact-sparse-dp",
                notes=("no feasible assignment found",),
            )

    best_key = None
    best_label: Label | None = None
    for lab in dp.values():
        key = (-lab.bits, lab.power, lab.vec)
        if best_key is None or key < best_key:
            best_key = key
            best_label = lab
    assert best_label is not None
    return Solution(
        levels=best_label.vec,
        bits=best_label.bits,
        power=best_label.power,
        band_powers=best_label.band_power,
        status="optimal",
        method="exact-sparse-dp",
    )


def _prefix_better(candidate: Label, incumbent: Label) -> bool:
    """Merge rule for one resource key: more bits, then lex-smaller vector."""
    if candidate.bits != incumbent.bits:
        return candidate.bits > incumbent.bits
    return candidate.vec < incumbent.vec


def solve_exact(
    problem: ConfigProblem,
    *,
    method: str = "auto",
    keep_all: bool = False,
) -> Solution:
    """Exact optimum with the stated tie-breaks.

    Parameters
    ----------
    method:
        ``"auto"`` (default) uses the Pareto-label DP (:func:`solve_pareto`),
        which is numeric-agnostic and compresses trade-off labels; ``"sparse"``
        forces the integer resource-state DP (:func:`solve_sparse`, a fast
        independent backend for small integral instances); ``"pareto"`` forces
        the Pareto backend.  The backends are cross-checked against exhaustive
        enumeration in the test suite.
    keep_all:
        Passed through to the Pareto backend (diagnostics only).
    """
    if method == "auto":
        method = "pareto"
    if method == "pareto":
        return solve_pareto(problem, keep_all=keep_all)
    if method == "sparse":
        return solve_sparse(problem)
    raise ConfigError(f"unknown solver method {method!r}; expected auto/pareto/sparse")


def _iter_bruteforce_assignments(
    problem: ConfigProblem,
) -> Iterator[tuple[tuple[int, ...], object, tuple[object, ...]]]:
    """Yield every feasible assignment as ``(levels, power, band_powers)``."""
    n = problem.n
    nb = len(problem.bands)
    choice_lists = [
        (0,) if c.masked else c.table.levels for c in problem.carriers
    ]
    for combo in product(*choice_lists):
        levels = tuple(int(x) for x in combo)
        ok = True
        for i, j in problem.active_edges:
            if abs(levels[i] - levels[j]) > problem.max_level_diff:
                ok = False
                break
        if not ok:
            continue
        power = 0
        band_power = [0] * nb
        for i, level in enumerate(levels):
            p = problem.carriers[i].table.power(level)
            power += p
            for bk in problem.carrier_band_membership[i]:
                band_power[bk] += p
        if power > problem.total_power:
            continue
        if any(band_power[k] > problem.bands[k].power_limit for k in range(nb)):
            continue
        yield levels, power, tuple(band_power)


def solve_bruteforce(problem: ConfigProblem, *, max_assignments: int = 200_000) -> Solution:
    """Independent exhaustive solver (oracle for small instances).

    Raises :class:`ConfigError` if the Cartesian product exceeds
    ``max_assignments``.
    """
    from .model import ConfigError

    total_combos = 1
    for c in problem.carriers:
        total_combos *= 1 if c.masked else len(c.table)
    if total_combos > max_assignments:
        raise ConfigError(
            f"brute-force enumeration too large: {total_combos} combinations "
            f"(limit {max_assignments}); use solve_exact"
        )

    best_key = None
    best_levels: tuple[int, ...] | None = None
    best_power = 0
    best_band: tuple[object, ...] = ()
    for levels, power, band_power in _iter_bruteforce_assignments(problem):
        bits = sum(levels)
        key = (-bits, power, levels)
        if best_key is None or key < best_key:
            best_key = key
            best_levels = levels
            best_power = power
            best_band = band_power

    if best_levels is None:
        return Solution(
            levels=(0,) * problem.n,
            bits=0,
            power=0,
            band_powers=(0,) * len(problem.bands),
            status="infeasible",
            method="bruteforce",
        )
    return Solution(
        levels=best_levels,
        bits=sum(best_levels),
        power=best_power,
        band_powers=best_band,
        status="optimal",
        method="bruteforce",
    )


def verify_against_bruteforce(problem: ConfigProblem) -> bool:
    """Assert the Pareto DP agrees with exhaustive enumeration.

    Convenience helper used by the test suite.
    """
    exact = solve_exact(problem)
    brute = solve_bruteforce(problem)
    if exact.levels != brute.levels or exact.bits != brute.bits:
        raise AssertionError(
            f"DP/Brute mismatch:\nDP    : {exact}\nBrute : {brute}"
        )
    if exact.power != brute.power or exact.band_powers != brute.band_powers:
        raise AssertionError(
            f"DP/Brute power mismatch:\nDP    : {exact.power} {exact.band_powers}\n"
            f"Brute : {brute.power} {brute.band_powers}"
        )
    return True
