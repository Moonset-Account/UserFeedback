"""Proof-of-inconsistency tooling used by the conflict report.

The brief distinguishes two situations:

* a gross reading contradicts its own contents (a single record with no
  solution) -- easy to spot;
* every gross reading can be explained on its own, yet the records taken
  together have no solution.

For the second situation the useful object is a *minimal inconsistent core*:
a small set of records that is infeasible as a whole while every proper
subset of it is feasible.  That core, together with the hand-over legs it
brackets, is exactly the list the brief asks for.

Search is bounded: cores are looked for at increasing cardinality up to
``max_size`` with a hard cap on how many candidate subsets are tried.  When no
core that small is found, :func:`greedy_inconsistent_core` shrinks the whole
set to an irreducible (not necessarily minimum) subset.
"""

from __future__ import annotations

from itertools import combinations
from typing import List, Optional, Sequence

from .build import BuiltModel
from .solver import SolverLimit, is_feasible

#: Safety cap on subsets examined while looking for a small core.
MAX_CANDIDATES = 20_000


def _subset_feasible(model: BuiltModel, indices: Sequence[int],
                     node_limit: int = 200_000) -> Optional[bool]:
    """Feasibility of just these constraints, over their own variables.

    Implied difference constraints (``model.aux``) are included exactly when
    all of the records they derive from are among ``indices``; they never
    change satisfiability, they only speed propagation up.
    """
    subset = [model.constraints[i] for i in indices]
    if not subset:
        return True
    keep_ids = {model.meta[i].record_id for i in indices}
    subset += model.aux_for(keep_ids)
    names = sorted({n for con in subset for n, _ in con.terms})
    domains = {n: model.domains[n] for n in names}
    try:
        return is_feasible(domains, subset, node_limit=node_limit)
    except SolverLimit:
        return None


def minimal_inconsistent_core(model: BuiltModel,
                              max_size: int = 3) -> List[int]:
    """Find a smallest infeasible set of records, or ``[]`` if none small.

    Every record kind is eligible (box weighings and single-item weighings);
    the caller can map indices back to record ids.  Only genuinely infeasible
    cores are returned, and the search stops at the first (smallest) one.
    """
    cand = list(range(len(model.constraints)))
    tried = 0
    for size in range(1, min(max_size, len(cand)) + 1):
        for combo in combinations(cand, size):
            tried += 1
            if tried > MAX_CANDIDATES:
                return []
            if _subset_feasible(model, combo) is False:
                return list(combo)
    return []


def greedy_inconsistent_core(model: BuiltModel) -> List[int]:
    """Shrink the full constraint set to an infeasible subset greedily.

    Assumes the full set is already infeasible (the caller checks that first).
    Aux constraints follow their parent records automatically.
    """
    keep = list(range(len(model.constraints)))
    changed = True
    while changed:
        changed = False
        for idx in list(keep):
            trial = [i for i in keep if i != idx]
            if _subset_feasible(model, trial) is False:
                keep = trial
                changed = True
    return keep


def core_is_minimal(model: BuiltModel, indices: Sequence[int]) -> bool:
    """True when every proper subset of ``indices`` is feasible."""
    if _subset_feasible(model, indices) is not False:
        return False
    for drop in range(len(indices)):
        rest = [i for j, i in enumerate(indices) if j != drop]
        if _subset_feasible(model, rest) is not True:
            return False
    return True
