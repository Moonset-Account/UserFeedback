"""Choosing the smallest exportable closure for one version.

Problem statement
-----------------
Given a proof graph (packages with sizes, witnesses, covered checks,
prerequisite packages, disclosure levels), a version (required checks plus a
minimum number of independent witnesses per check), institution groups (which
institutions are *not* mutually independent) and an export ceiling:

    select a set S of packages such that
      * S is prerequisite-closed: every prerequisite of a selected package is
        selected (cycles are allowed and treated as strongly connected blobs),
      * every package in S is exportable: its disclosure level is at or below
        the ceiling,
      * every required check c has at least ``k_c`` witnesses in S that come
        from pairwise distinct institution groups,
    minimising the total size of S.

Structure of the solution
-------------------------
Prerequisite closure is monotone, so the optimal S is exactly the closure of
the witnesses it uses: pulling in extra packages can only add size.  We
therefore search over closed sets, starting from a greedy upper bound and
repeatedly adding the closure of one witness for an as-yet-underserved check.
Coverage is counted in *distinct institution groups*, which is exactly the
independence rule.

The search is a branch-and-bound over arbitrary-precision bitmasks, memoised on
the selected mask, so it returns a true *minimum total size* rather than a
greedy approximation.  Nodes are pruned by an admissible lower bound: for each
unsatisfied check, the cheapest ``deficit`` candidate sizes, summed across
groups of checks that share no candidate (so a package serving several checks
is never double-counted).  Because the objective is size alone, equal-cost
alternatives are not enumerated -- that is what makes tie-heavy graphs blow up;
the deterministic, sorted option order makes the returned minimum
reproducible.

Feasibility and gaps
--------------------
Exportability is a per-package property, so the set of *usable* packages (those
whose entire prerequisite closure is exportable) can be computed up front.  The
version is infeasible exactly when some required check has fewer than ``k``
distinct institution groups among usable packages covering it.  In that case
:func:`trim` returns the uncovered checks together with the blocked candidate
packages and the precise prerequisite reference that drags in a
non-exportable package, without attempting a partial selection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .disclosure import check_level, is_exportable
from .model import Graph, TrimmingError, Version


@dataclass(frozen=True)
class Witness:
    package: str
    institution: str
    group: str


@dataclass(frozen=True)
class BlockedCandidate:
    """A package that could witness a check but cannot be exported."""

    package: str
    group: str
    adds_independent_group: bool
    blocking_package: str
    blocking_disclosure: str
    path: Tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "package": self.package,
            "group": self.group,
            "adds_independent_group": self.adds_independent_group,
            "blocking_package": self.blocking_package,
            "blocking_disclosure": self.blocking_disclosure,
            "path": list(self.path),
        }


@dataclass(frozen=True)
class Gap:
    check: str
    required_witnesses: int
    available_groups: Tuple[str, ...]
    blocked_candidates: Tuple[BlockedCandidate, ...]
    reason: str

    def as_dict(self) -> dict:
        return {
            "check": self.check,
            "required_witnesses": self.required_witnesses,
            "available_groups": list(self.available_groups),
            "blocked_candidates": [c.as_dict() for c in self.blocked_candidates],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class TrimResult:
    feasible: bool
    version: str
    ceiling: str
    selection: Tuple[str, ...] = ()
    total_size: int = 0
    witnesses: Mapping[str, Tuple[Witness, ...]] = field(default_factory=dict)
    gaps: Tuple[Gap, ...] = ()
    # Component digests attested by the selected packages, and the per-package
    # manifest that lets a downstream reader re-derive them.
    attested_components: Tuple[str, ...] = ()
    manifest: Mapping[str, Mapping[str, object]] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "version": self.version,
            "ceiling": self.ceiling,
            "total_size": self.total_size,
            "selection": list(self.selection),
            "attested_components": list(self.attested_components),
            "manifest": {
                pid: dict(details) for pid, details in sorted(self.manifest.items())
            },
            "witnesses": {
                check: [
                    {
                        "package": w.package,
                        "institution": w.institution,
                        "group": w.group,
                    }
                    for w in witnesses
                ]
                for check, witnesses in sorted(self.witnesses.items())
            },
            "gaps": [gap.as_dict() for gap in self.gaps],
        }


# --------------------------------------------------------------------------- #
# Prerequisite closure
# --------------------------------------------------------------------------- #


def _closure(graph: Graph, package_id: str) -> frozenset[str]:
    """All packages reachable from ``package_id`` via prerequisite edges.

    Cycle-safe: the visited set bounds the walk, so a cycle such as a -> b -> a
    terminates and both nodes end up in the closure.  The package is always a
    member of its own closure.
    """
    seen: set[str] = set()
    stack = [package_id]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(graph.packages[current].prereqs)
    return frozenset(seen)


def _closure_cache(graph: Graph) -> Dict[str, frozenset[str]]:
    cache: Dict[str, frozenset[str]] = {}

    def visit(package_id: str) -> frozenset[str]:
        cached = cache.get(package_id)
        if cached is not None:
            return cached
        result = _closure(graph, package_id)
        cache[package_id] = result
        return result

    for package_id in graph.package_ids():
        visit(package_id)
    return cache


def _blocking_path(
    graph: Graph, start: str, ceiling: str
) -> Tuple[Optional[str], Tuple[str, ...]]:
    """Shortest prerequisite path from ``start`` to a non-exportable package.

    Returns ``(blocking_package, path)`` or ``(None, ())`` if the whole closure
    is exportable.  BFS explores prerequisites in sorted order so the reported
    path is deterministic.
    """
    if not is_exportable(graph.packages[start].disclosure, ceiling):
        return start, (start,)
    queue: List[Tuple[str, Tuple[str, ...]]] = [(start, (start,))]
    visited = {start}
    while queue:
        node, path = queue.pop(0)
        for prereq in sorted(graph.packages[node].prereqs):
            if prereq in visited:
                continue
            visited.add(prereq)
            next_path = path + (prereq,)
            if not is_exportable(graph.packages[prereq].disclosure, ceiling):
                return prereq, next_path
            queue.append((prereq, next_path))
    return None, ()


# --------------------------------------------------------------------------- #
# Feasibility diagnostics
# --------------------------------------------------------------------------- #


def _diagnose(
    graph: Graph,
    version: Version,
    ceiling: str,
    usable: Mapping[str, bool],
    group_of: Mapping[str, str],
) -> Tuple[Gap, ...]:
    gaps: List[Gap] = []
    covering_all: Dict[str, List[str]] = {c: [] for c in version.required_checks}
    for package in graph.packages.values():
        for check in package.covers:
            if check in covering_all:
                covering_all[check].append(package.id)

    for check in version.required_checks:
        required = version.minimum_for(check)
        candidates = sorted(covering_all[check])
        usable_candidates = [pid for pid in candidates if usable[pid]]
        available_groups = sorted({group_of[pid] for pid in usable_candidates})
        if len(available_groups) >= required:
            continue

        blocked: List[BlockedCandidate] = []
        for pid in candidates:
            if usable[pid]:
                continue
            blocker, path = _blocking_path(graph, pid, ceiling)
            assert blocker is not None  # unusable => some package above ceiling
            group = group_of[pid]
            blocked.append(
                BlockedCandidate(
                    package=pid,
                    group=group,
                    adds_independent_group=group not in available_groups,
                    blocking_package=blocker,
                    blocking_disclosure=graph.packages[blocker].disclosure,
                    path=path,
                )
            )

        if not candidates:
            reason = f"no package covers check {check!r}"
        elif not usable_candidates:
            reason = (
                f"every package covering check {check!r} is blocked by the "
                f"export ceiling {ceiling!r}"
            )
        else:
            group_adders = [c for c in blocked if c.adds_independent_group]
            reason = (
                f"check {check!r} needs {required} independent group(s) but "
                f"only {len(available_groups)} are exportable"
            )
            if group_adders:
                reason += (
                    f"; {len(group_adders)} blocked candidate(s) would add a "
                    "new group"
                )
            else:
                reason += (
                    "; the blocked candidate(s) would not add a new group"
                )
        gaps.append(
            Gap(
                check=check,
                required_witnesses=required,
                available_groups=tuple(available_groups),
                blocked_candidates=tuple(
                    sorted(blocked, key=lambda b: b.package)
                ),
                reason=reason,
            )
        )
    return tuple(gaps)


# --------------------------------------------------------------------------- #
# Exact minimisation
# --------------------------------------------------------------------------- #


class _Search:
    def __init__(
        self,
        graph: Graph,
        version: Version,
        usable_ids: Sequence[str],
    ) -> None:
        self.graph = graph
        self.version = version
        self.ids = tuple(usable_ids)  # sorted
        self.index = {pid: i for i, pid in enumerate(self.ids)}
        self.sizes = [graph.packages[pid].size for pid in self.ids]
        self.groups = [graph.group_of(graph.packages[pid].institution) for pid in self.ids]
        self.covers = [
            frozenset(c for c in graph.packages[pid].covers
                      if c in version.required_checks)
            for pid in self.ids
        ]
        self.required = tuple(version.required_checks)
        self.needed = {c: version.minimum_for(c) for c in self.required}
        closure_cache = _closure_cache(graph)
        self.closure_mask: List[int] = []
        for pid in self.ids:
            mask = 0
            for member in closure_cache[pid]:
                mask |= 1 << self.index[member]
            self.closure_mask.append(mask)
        self.cover_mask: Dict[str, int] = {}
        for check in self.required:
            mask = 0
            for i, covers in enumerate(self.covers):
                if check in covers:
                    mask |= 1 << i
            self.cover_mask[check] = mask

        self.best_cost: Optional[int] = None
        self.best_mask: Optional[int] = None
        self.seen: set[int] = set()

    # -- helpers ---------------------------------------------------------- #

    def _bits(self, mask: int) -> Iterable[int]:
        while mask:
            low = mask & -mask
            yield low.bit_length() - 1
            mask ^= low

    def _cost(self, mask: int) -> int:
        return sum(self.sizes[i] for i in self._bits(mask))

    def _added_cost(self, selected: int, new_mask: int) -> int:
        return sum(self.sizes[i] for i in self._bits(new_mask & ~selected))

    def _group_counts(self, mask: int) -> Dict[str, set[str]]:
        counts: Dict[str, set[str]] = {c: set() for c in self.required}
        for i in self._bits(mask):
            for check in self.covers[i]:
                counts[check].add(self.groups[i])
        return counts

    def _unsatisfied(self, mask: int) -> List[str]:
        counts = self._group_counts(mask)
        return [c for c in self.required if len(counts[c]) < self.needed[c]]

    # -- greedy upper bound ---------------------------------------------- #

    def greedy(self) -> int:
        selected = 0
        while True:
            unsatisfied = self._unsatisfied(selected)
            if not unsatisfied:
                return selected
            best_choice = None
            best_added = None
            for check in unsatisfied:
                used = {
                    self.groups[i]
                    for i in self._bits(selected)
                    if check in self.covers[i]
                }
                for i in self._bits(self.cover_mask[check]):
                    if self.groups[i] in used:
                        continue
                    added = self._added_cost(selected, self.closure_mask[i])
                    if best_added is None or added < best_added:
                        best_added = added
                        best_choice = i
            if best_choice is None:  # pragma: no cover - feasibility checked
                raise TrimmingError(
                    "internal error: greedy could not satisfy a feasible version"
                )
            selected |= self.closure_mask[best_choice]

    # -- admissible lower bound ------------------------------------------ #

    def _candidate_indices(self, check: str, selected: int) -> List[int]:
        used = {
            self.groups[i]
            for i in self._bits(selected)
            if check in self.covers[i]
        }
        return [
            i
            for i in self._bits(self.cover_mask[check])
            if self.groups[i] not in used
        ]

    def _deficit(self, check: str, selected: int) -> int:
        have = len(
            {
                self.groups[i]
                for i in self._bits(selected)
                if check in self.covers[i]
            }
        )
        return max(0, self.needed[check] - have)

    def _lower_bound(self, selected: int, unsatisfied: Sequence[str]) -> float:
        """A cost no completion of ``selected`` can undercut.

        Each unsatisfied check needs ``deficit`` further packages from fresh
        institution groups.  Those packages must be selected, so the sum of the
        ``deficit`` cheapest candidate *sizes* is a lower bound for that check
        (prerequisite costs are ignored, which only makes the bound smaller and
        therefore still admissible).

        Summing per-check bounds is only valid when their candidate package
        sets are disjoint -- otherwise a single package could satisfy several
        checks at once.  We therefore split the unsatisfied checks into
        connected components of the "shares a candidate" relation and take the
        *maximum* inside each component, summing across components.  Packages
        that serve two components would have made those components overlap, so
        the components' additions are genuinely independent.
        """
        # deficit per check and cheapest-deficit cost per check
        per_check: Dict[str, Tuple[int, float]] = {}
        for check in unsatisfied:
            deficit = self._deficit(check, selected)
            if deficit == 0:
                continue
            candidates = self._candidate_indices(check, selected)
            if len(candidates) < deficit:
                return float("inf")
            cheapest = sorted(self.sizes[i] for i in candidates)[:deficit]
            per_check[check] = (deficit, float(sum(cheapest)))
        if not per_check:
            return 0.0

        # Union-find over checks that share a candidate package index.
        parent = {check: check for check in per_check}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        owners: Dict[int, str] = {}
        for check in per_check:
            for i in self._candidate_indices(check, selected):
                other = owners.get(i)
                if other is not None:
                    union(check, other)
                else:
                    owners[i] = check

        component_max: Dict[str, float] = {}
        for check, (_, cost) in per_check.items():
            root = find(check)
            component_max[root] = max(component_max.get(root, 0.0), cost)
        return sum(component_max.values())

    # -- branch and bound ------------------------------------------------- #

    def search(self, selected: int) -> None:
        # The objective is total size only.  Sizes are non-negative, so a
        # partial selection whose cost already reaches the incumbent cannot be
        # completed into a strictly cheaper one and is pruned.  Ties are
        # resolved by the deterministic search order (options are sorted), not
        # by further exploration: enumerating equal-cost alternatives is what
        # makes tie-heavy graphs explode, and any minimum-size set is acceptable.
        if self.best_cost is not None:
            cost = self._cost(selected)
            if cost >= self.best_cost:
                return
        if selected in self.seen:
            return
        self.seen.add(selected)
        cost = self._cost(selected)

        unsatisfied = self._unsatisfied(selected)
        if not unsatisfied:
            self.best_cost = cost
            self.best_mask = selected
            return

        if self.best_cost is not None and cost + self._lower_bound(
            selected, unsatisfied
        ) >= self.best_cost:
            return

        # Branch on the check with the fewest packaging options, to keep the
        # branching factor small.
        def options_for(check: str) -> List[int]:
            used = {
                self.groups[i]
                for i in self._bits(selected)
                if check in self.covers[i]
            }
            return [
                i
                for i in self._bits(self.cover_mask[check])
                if self.groups[i] not in used
            ]

        chosen_check = min(unsatisfied, key=lambda c: (len(options_for(c)), c))
        options = options_for(chosen_check)
        if not options:
            # Cannot happen from a feasible start, but keep the search total.
            return
        options.sort(key=lambda i: (self._added_cost(selected, self.closure_mask[i]), i))
        for i in options:
            new_mask = selected | self.closure_mask[i]
            if new_mask == selected:
                continue
            new_cost = cost + self._added_cost(selected, self.closure_mask[i])
            if self.best_cost is not None and new_cost >= self.best_cost:
                continue
            self.search(new_mask)

    def _selection_tuple(self, mask: int) -> Tuple[str, ...]:
        return tuple(self.ids[i] for i in self._bits(mask))

    def run(self) -> Tuple[int, Tuple[str, ...]]:
        seed = self.greedy()
        self.best_mask = seed
        self.best_cost = self._cost(seed)
        self.search(0)
        assert self.best_mask is not None and self.best_cost is not None
        return self.best_cost, self._selection_tuple(self.best_mask)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def _witnesses(
    graph: Graph, version: Version, selection: Sequence[str]
) -> Dict[str, Tuple[Witness, ...]]:
    selected = set(selection)
    result: Dict[str, Tuple[Witness, ...]] = {}
    for check in version.required_checks:
        required = version.minimum_for(check)
        by_group: Dict[str, List[str]] = {}
        for pid in sorted(selected):
            package = graph.packages[pid]
            if check not in package.covers:
                continue
            group = graph.group_of(package.institution)
            by_group.setdefault(group, []).append(pid)
        chosen: List[Witness] = []
        for group in sorted(by_group):
            if len(chosen) >= required:
                break
            pid = by_group[group][0]
            chosen.append(
                Witness(
                    package=pid,
                    institution=graph.packages[pid].institution,
                    group=group,
                )
            )
        result[check] = tuple(chosen)
    return result


def trim(graph: Graph, version_id: str, ceiling: str) -> TrimResult:
    """Return the minimum-size exportable closure for ``version_id``.

    ``ceiling`` is the furthest disclosure level that may leave the
    organisation; packages above it can never be selected.  When no feasible
    closure exists, the result is infeasible and carries the uncovered checks
    with the blocking references.
    """
    check_level(ceiling, "ceiling")
    version = graph.versions.get(version_id)
    if version is None:
        raise TrimmingError(
            f"unknown version {version_id!r}; known versions: "
            f"{list(graph.version_ids())}"
        )

    closure_cache = _closure_cache(graph)
    usable: Dict[str, bool] = {}
    group_of: Dict[str, str] = {}
    for pid in graph.package_ids():
        package = graph.packages[pid]
        group_of[pid] = graph.group_of(package.institution)
        usable[pid] = all(
            is_exportable(graph.packages[member].disclosure, ceiling)
            for member in closure_cache[pid]
        )

    gaps = _diagnose(graph, version, ceiling, usable, group_of)
    if gaps:
        return TrimResult(
            feasible=False,
            version=version_id,
            ceiling=ceiling,
            gaps=gaps,
        )

    usable_ids = [pid for pid in graph.package_ids() if usable[pid]]
    search = _Search(graph, version, usable_ids)
    total, selection = search.run()
    components: set[str] = set()
    manifest: Dict[str, Mapping[str, object]] = {}
    for pid in selection:
        package = graph.packages[pid]
        components.update(package.components)
        manifest[pid] = {
            "size": package.size,
            "institution": package.institution,
            "group": graph.group_of(package.institution),
            "disclosure": package.disclosure,
            "role": list(package.role),
            "components": list(package.components),
            "covers": list(package.covers),
            "prereqs": list(package.prereqs),
        }
    return TrimResult(
        feasible=True,
        version=version_id,
        ceiling=ceiling,
        selection=selection,
        total_size=total,
        witnesses=_witnesses(graph, version, selection),
        attested_components=tuple(sorted(components)),
        manifest=manifest,
    )


def verify_result(graph: Graph, version_id: str, result: TrimResult) -> None:
    """Re-check a result against the graph; raise :class:`TrimmingError` on error.

    This is an independent audit of the invariants the solver promises:
    prerequisite closure, exportability, witness independence/counts, and the
    reported total size.  It deliberately re-derives everything from the graph
    rather than trusting the solver's bookkeeping.
    """
    if not result.feasible:
        raise TrimmingError("cannot verify an infeasible result's selection")
    version = graph.versions.get(version_id)
    if version is None or result.version != version_id:
        raise TrimmingError(f"result does not describe version {version_id!r}")
    selection = set(result.selection)
    if len(selection) != len(result.selection):
        raise TrimmingError("selection contains duplicate package ids")
    for pid in selection:
        package = graph.packages.get(pid)
        if package is None:
            raise TrimmingError(f"selection contains unknown package {pid!r}")
        if not is_exportable(package.disclosure, result.ceiling):
            raise TrimmingError(
                f"selected package {pid!r} ({package.disclosure}) exceeds "
                f"ceiling {result.ceiling!r}"
            )
        for prereq in package.prereqs:
            if prereq not in selection:
                raise TrimmingError(
                    f"selected package {pid!r} is missing prerequisite {prereq!r}"
                )
    recomputed = sum(graph.packages[pid].size for pid in selection)
    if recomputed != result.total_size:
        raise TrimmingError(
            f"total size {result.total_size} != recomputed {recomputed}"
        )
    for check in version.required_checks:
        required = version.minimum_for(check)
        groups = {
            graph.group_of(graph.packages[pid].institution)
            for pid in selection
            if check in graph.packages[pid].covers
        }
        if len(groups) < required:
            raise TrimmingError(
                f"check {check!r} has {len(groups)} independent group(s), "
                f"needs {required}"
            )
        reported = result.witnesses.get(check, ())
        if len(reported) < required:
            raise TrimmingError(
                f"check {check!r} reports {len(reported)} witnesses, "
                f"needs {required}"
            )
        report_groups = set()
        for witness in reported:
            if witness.package not in selection:
                raise TrimmingError(
                    f"witness {witness.package!r} for {check!r} is not selected"
                )
            if check not in graph.packages[witness.package].covers:
                raise TrimmingError(
                    f"witness {witness.package!r} does not cover {check!r}"
                )
            actual_group = graph.group_of(
                graph.packages[witness.package].institution
            )
            if witness.group != actual_group:
                raise TrimmingError(
                    f"witness {witness.package!r} reports group "
                    f"{witness.group!r}, expected {actual_group!r}"
                )
            if actual_group in report_groups:
                raise TrimmingError(
                    f"check {check!r} reports two witnesses from group "
                    f"{actual_group!r}"
                )
            report_groups.add(actual_group)
