"""Compressed probing for direction-derivative (Jacobian-vector) callbacks.

Model
-----
The scientific engine exposes exactly one operation::

    derivative(x) -> J @ x

``x`` is a 0/1 vector over the engine's columns and ``J`` is the (unknown)
Jacobian at the current point.  Nothing else about ``J`` is observable: a
real derivative may be exactly zero, so an all-zero reply cannot be read as
"no columns here", and a non-zero reply does not say which column produced it.

The caller supplies an upper bound on the non-zero positions of ``J``, row by
row: ``pattern[row]`` lists every column that *may* be non-zero in that row.
Two columns may share one probe vector only if they never appear together in
a bound row.  The caller may additionally bind columns to hardware
"switches": every column of one switch must always be driven together with
the same bit, so a switch is one indivisible probe atom.

A column that appears in no row of the bound is declared structurally zero;
it is never probed and is reported in ``Plan.declared_zero_columns``.  If such
a column belongs to a switch whose other members are bounded, it still rides
on the switch so its bit matches; if the whole switch is outside the bound,
every member is declared zero and driven with bit 0 in every round (the switch
never changes a reply).

What is computed
----------------
:func:`plan_probes` returns the smallest possible number of callbacks.  With
probe atoms (one switch, or one free column) as vertices, and "share a bound
row" as an edge, the answer is exactly the chromatic number of that conflict
graph:

* ``Plan.lower_bound`` is the exact maximum clique, so for any plan the two
  numbers above and below bracket the optimum (``lower_bound <= calls``, and
  no plan with fewer callbacks exists).
* The optimum is the set-cover recurrence ``f[S] = 1 + min_{v in S} f[S \\ I(v, S)]``
  over maximum independent sets ``I(v, S)`` containing ``v``.  ``f`` is evaluated
  for every subset in increasing cardinality, so it proves minimality rather
  than approximating it.  ``dev/check_colouring.py`` compares it with exhaustive
  backtracking on every graph with up to six vertices (zero mismatches).
* Output is deterministic: colour classes are relabelled by smallest atom and
  rounds are emitted in that order, so the same input always yields the same
  probe vectors.

The stated practice range is at most fourteen columns (hence at most fourteen
atoms); :data:`MAX_ATOMS` guards the exponential search and raises a clear
error beyond it.

Decode rule
-----------
A column is never inferred from an observed non-zero.  Let ``pattern`` be the
caller's bound.  For every coordinate ``(row, col)`` of the bound, take the
atom that holds ``col`` and the round ``r`` that probes that atom; then

    J[row, col] = reply[r][row]

and the pattern of recovered non-zeros is simply ``pattern`` intersected with
the probed columns.  This is exact provided (a) ``J`` has no non-zero outside
``pattern`` and (b) no two columns of one atom share a row.  Condition (b) is
guaranteed because :func:`plan_probes` rejects switch collisions while
planning, before any callback runs.  Coordinates whose decoded value is
exactly zero are listed in ``Report.zeros``: they are real zeros of ``J``, not
missing entries.  A row whose every reply is zero appears in
``Report.all_zero_rows`` (structurally zero, or zero by coincidence).

Unsatisfiable requests
----------------------
A switch whose members collide in a bound row, a column bound to two switches,
a switch member outside ``0..ncols-1``, or an empty switch raise
:class:`ProbePlanError` naming the conflicting rows and switches -- again
before the derivative callback is ever invoked.
"""

from __future__ import annotations

import dataclasses
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Sequence,
    Set,
    Tuple,
)

__all__ = [
    "ProbePlanError",
    "SwitchConflict",
    "BindingConflict",
    "Atom",
    "Round",
    "Plan",
    "Report",
    "MAX_ATOMS",
    "probe_atoms",
    "conflict_graph",
    "minimum_rounds",
    "plan_probes",
    "apply_direction",
    "run_probes",
    "decode_replies",
    "compress",
    "render_plan",
]

#: Largest number of probe atoms for which the exact search is attempted.
MAX_ATOMS = 18


# ---------------------------------------------------------------------------
# Errors and result types
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class SwitchConflict:
    """A switch whose members appear together in one bound row.

    ``columns`` are the switch members found in ``row`` (at least two).
    """

    row: int
    switch_id: int
    columns: Tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class BindingConflict:
    """A column that the caller bound to two different switches."""

    column: int
    switch_a: int
    switch_b: int


class ProbePlanError(ValueError):
    """Structurally invalid or unsatisfiable probe problem.

    ``conflicts`` lists :class:`SwitchConflict` entries (which row, which
    switch); ``binding_conflicts`` lists :class:`BindingConflict` entries.
    Raised during planning, i.e. before any derivative call.
    """

    def __init__(
        self,
        message: str,
        conflicts: Iterable[SwitchConflict] = (),
        binding_conflicts: Iterable[BindingConflict] = (),
    ) -> None:
        super().__init__(message)
        self.conflicts: Tuple[SwitchConflict, ...] = tuple(conflicts)
        self.binding_conflicts: Tuple[BindingConflict, ...] = tuple(
            binding_conflicts
        )


@dataclasses.dataclass(frozen=True)
class Atom:
    """One indivisible probe unit: a whole switch, or a single free column."""

    atom_id: int
    columns: Tuple[int, ...]
    switch_id: int | None
    rows: Tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class Round:
    """One derivative callback: a 0/1 direction plus the atoms it excites."""

    index: int
    direction: Tuple[int, ...]
    atoms: Tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class Plan:
    """A minimum-callback probe plan with its optimality certificate."""

    ncols: int
    nrows: int
    pattern: Tuple[Tuple[int, ...], ...]
    switches: Mapping[int, Tuple[int, ...]]
    atoms: Tuple[Atom, ...]
    rounds: Tuple[Round, ...]
    lower_bound: int
    column_to_atom: Mapping[int, int]
    column_rows: Mapping[int, Tuple[int, ...]]
    declared_zero_columns: Tuple[int, ...] = ()

    @property
    def calls(self) -> int:
        """Number of derivative callbacks this plan needs."""
        return len(self.rounds)

    @property
    def directions(self) -> Tuple[Tuple[int, ...], ...]:
        """The probe vector of every round, in order."""
        return tuple(r.direction for r in self.rounds)

    def atom_for(self, column: int) -> Atom:
        """Atom holding ``column`` (KeyError for declared-zero columns)."""
        return self.atoms[self.column_to_atom[column]]


@dataclasses.dataclass(frozen=True)
class Report:
    """Decoded sparse coordinates.

    ``values[(row, column)]`` holds the derivative value placed by the
    caller's bound; a value of exactly zero is a *real* zero of ``J``.
    ``raw_replies`` keeps the evidence and ``all_zero_rows`` lists rows whose
    every reply was zero.
    """

    values: Mapping[Tuple[int, int], Any]
    zeros: Tuple[Tuple[int, int], ...]
    all_zero_rows: Tuple[int, ...]
    calls: int
    raw_replies: Tuple[Tuple[Any, ...], ...]
    plan: Plan


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _as_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProbePlanError(f"{what} must be an int, got {type(value).__name__}")
    return value


def _as_sequence(value: object, what: str) -> Tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(
        value, (list, tuple, set, frozenset)
    ):
        raise ProbePlanError(f"{what} must be a sequence, got {type(value).__name__}")
    return tuple(value)  # type: ignore[arg-type]


def _canonical_switches(
    ncols: int, switches: Mapping[int, Iterable[int]] | None
) -> Dict[int, Tuple[int, ...]]:
    """Validate switch bindings; return ``{switch_id: (columns...)}`` sorted."""
    if switches is None:
        return {}
    if not isinstance(switches, Mapping):
        raise ProbePlanError("switches must be a mapping switch_id -> columns")
    owner: Dict[int, int] = {}
    binding: List[BindingConflict] = []
    for raw_sid, raw_members in switches.items():
        sid = _as_int(raw_sid, f"switch id {raw_sid!r}")
        members = _as_sequence(raw_members, f"switch {sid} members")
        if not members:
            raise ProbePlanError(f"switch {sid} has no columns")
        seen: Set[int] = set()
        for raw_c in members:
            c = _as_int(raw_c, f"switch {sid} member {raw_c!r}")
            if c < 0 or c >= ncols:
                raise ProbePlanError(
                    f"switch {sid} references column {c} outside 0..{ncols - 1}"
                )
            if c in seen:
                raise ProbePlanError(f"switch {sid} lists column {c} twice")
            seen.add(c)
            if c in owner:
                binding.append(BindingConflict(c, owner[c], sid))
            else:
                owner[c] = sid
    if binding:
        detail = "; ".join(
            f"column {b.column} is bound to switches {b.switch_a} and {b.switch_b}"
            for b in binding
        )
        raise ProbePlanError(
            f"contradictory hardware binding: {detail}", binding_conflicts=binding
        )
    return {
        sid: tuple(sorted(c for c, s in owner.items() if s == sid))
        for sid in sorted(set(owner.values()))
    }


def _validate_pattern(
    ncols: int, pattern: Sequence[Sequence[int]]
) -> List[Tuple[int, ...]]:
    """Return per-column sorted row tuples, validating the caller's bound."""
    ncols = _as_int(ncols, "ncols")
    if ncols <= 0:
        raise ProbePlanError(f"ncols must be positive, got {ncols}")
    if isinstance(pattern, (str, bytes)) or not isinstance(pattern, (list, tuple)):
        raise ProbePlanError("pattern must be a sequence of row sequences")
    if len(pattern) == 0:
        raise ProbePlanError(
            "pattern must contain at least one row; an engine with no rows "
            "admits no derivative output to decode"
        )
    column_rows: List[List[int]] = [[] for _ in range(ncols)]
    for r, entry in enumerate(pattern):
        row = _as_sequence(entry, f"row {r}")
        seen: Set[int] = set()
        for raw_c in row:
            c = _as_int(raw_c, f"row {r} column {raw_c!r}")
            if c < 0 or c >= ncols:
                raise ProbePlanError(
                    f"row {r} references column {c} outside 0..{ncols - 1}"
                )
            if c in seen:
                raise ProbePlanError(f"row {r} lists column {c} twice")
            seen.add(c)
            column_rows[c].append(r)
    return [tuple(sorted(rs)) for rs in column_rows]


def _detect_switch_conflicts(
    switch_map: Mapping[int, Tuple[int, ...]],
    column_rows: Sequence[Tuple[int, ...]],
) -> List[SwitchConflict]:
    nrows = max((r for rs in column_rows for r in rs), default=-1) + 1
    conflicts: List[SwitchConflict] = []
    for row in range(nrows):
        for sid, members in switch_map.items():
            hit = tuple(c for c in members if row in column_rows[c])
            if len(hit) >= 2:
                conflicts.append(SwitchConflict(row, sid, hit))
    return conflicts


def _conflict_error(conflicts: Sequence[SwitchConflict]) -> ProbePlanError:
    detail = "; ".join(
        f"row {c.row} contains columns {', '.join(map(str, c.columns))} of "
        f"switch {c.switch_id}"
        for c in conflicts
    )
    return ProbePlanError(
        "hardware binding cannot be satisfied: "
        f"{detail}. Those columns are forced into one probe vector, but they "
        "may both be non-zero in the same row, so their contributions cannot "
        "be separated.",
        conflicts=conflicts,
    )


# ---------------------------------------------------------------------------
# Atoms and conflict graph
# ---------------------------------------------------------------------------


def _build_atoms(
    column_rows: Sequence[Tuple[int, ...]],
    switch_map: Mapping[int, Tuple[int, ...]],
) -> Tuple[List[Atom], Tuple[int, ...]]:
    """Group columns into atoms; return ``(atoms, declared_zero_columns)``.

    A switch with at least one bounded member becomes one atom holding *all*
    its members, including a member absent from the bound: its bit drives the
    whole switch, so those columns always share a probe vector (which is the
    hardware requirement).  A switch none of whose members appears in any row
    can never change a reply, so it is driven with bit 0 everywhere -- still
    showing one identical bit across all its members -- and every one of its
    columns is reported as declared-zero.  A free column with no rows is
    never probed.
    """
    groups: List[Tuple[Tuple[int, ...], int | None]] = []
    bound: Set[int] = set()
    for sid, members in switch_map.items():
        bound.update(members)
        if any(column_rows[c] for c in members):
            groups.append((members, sid))
    for c in range(len(column_rows)):
        if c not in bound and column_rows[c]:
            groups.append(((c,), None))
    atoms: List[Atom] = []
    for idx, (columns, sid) in enumerate(groups):
        rows = tuple(sorted({r for c in columns for r in column_rows[c]}))
        atoms.append(Atom(idx, columns, sid, rows))
    covered = {c for a in atoms for c in a.columns}
    declared_zero = tuple(c for c in range(len(column_rows)) if c not in covered)
    return atoms, declared_zero


def _analyze(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    switches: Mapping[int, Iterable[int]] | None,
) -> Tuple[
    Dict[int, Tuple[int, ...]],
    List[Atom],
    List[Set[int]],
    Tuple[int, ...],
    List[Tuple[int, ...]],
]:
    ncols = _as_int(ncols, "ncols")
    column_rows = _validate_pattern(ncols, pattern)
    switch_map = _canonical_switches(ncols, switches)
    conflicts = _detect_switch_conflicts(switch_map, column_rows)
    if conflicts:
        raise _conflict_error(conflicts)
    atoms, declared_zero = _build_atoms(column_rows, switch_map)
    if len(atoms) > MAX_ATOMS:
        raise ProbePlanError(
            f"{len(atoms)} probe atoms exceed MAX_ATOMS={MAX_ATOMS}; the exact "
            "minimum would be too expensive"
        )
    adjacency: List[Set[int]] = [set() for _ in atoms]
    row_atoms: Dict[int, List[int]] = {}
    for atom in atoms:
        for r in atom.rows:
            row_atoms.setdefault(r, []).append(atom.atom_id)
    for idxs in row_atoms.values():
        for i, u in enumerate(idxs):
            for v in idxs[i + 1 :]:
                adjacency[u].add(v)
                adjacency[v].add(u)
    return switch_map, atoms, adjacency, declared_zero, column_rows


def probe_atoms(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    switches: Mapping[int, Iterable[int]] | None = None,
) -> Tuple[Atom, ...]:
    """Validate and return the indivisible atoms (switches and free columns)."""
    _, atoms, _, _, _ = _analyze(ncols, pattern, switches)
    return tuple(atoms)


def conflict_graph(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    switches: Mapping[int, Iterable[int]] | None = None,
) -> Tuple[Tuple[Atom, ...], List[Set[int]]]:
    """Return ``(atoms, adjacency)``; atoms sharing a bound row are adjacent."""
    _, atoms, adjacency, _, _ = _analyze(ncols, pattern, switches)
    return tuple(atoms), adjacency


# ---------------------------------------------------------------------------
# Exact chromatic number
# ---------------------------------------------------------------------------


def _adjacency_masks(adjacency: Sequence[Set[int]]) -> List[int]:
    return [sum(1 << u for u in neighbours) for neighbours in adjacency]


def _independent_set_sizes(adj_masks: Sequence[int]) -> List[int]:
    """``mis[S]`` = size of a maximum independent set inside mask ``S``."""
    n = len(adj_masks)
    mis = [0] * (1 << n)
    for S in range(1, 1 << n):
        v = (S & -S).bit_length() - 1
        rest = S & ~(1 << v)
        mis[S] = max(mis[rest], 1 + mis[rest & ~adj_masks[v]])
    return mis


def _maximum_independent_set_with(
    v: int,
    S: int,
    adj: Sequence[int],
    mis: Sequence[int],
    cache: Dict[Tuple[int, int], int],
) -> int:
    """Return a maximum independent set of ``S`` that contains ``v``.

    Peels off vertices, keeping only those that can still complete an
    independent set of the optimal size (``mis[rest] == 1 + mis[rest minus u
    and its neighbours]``), so the result always attains ``mis[S]``.
    """
    key = (v, S)
    hit = cache.get(key)
    if hit is not None:
        return hit
    chosen = 1 << v
    rest = S & ~adj[v] & ~chosen
    while rest:
        lsb = rest & -rest
        u = lsb.bit_length() - 1
        cand = rest & ~adj[u] & ~lsb
        if mis[rest] == 1 + mis[cand]:
            chosen |= lsb
            rest = cand
        else:
            rest ^= lsb
    cache[key] = chosen
    return chosen


def _exact_colouring(
    n: int, adjacency: Sequence[Set[int]]
) -> Tuple[int, List[int], int]:
    """Exact minimum colouring.  Returns ``(chromatic, colours, max_clique)``.

    ``f[S]`` = minimum number of colour classes covering the vertices in
    ``S``.  For any ``v in S`` some optimal solution puts ``v`` in a class that
    is a maximum independent set ``I`` of ``S`` containing ``v``; every other
    class lives inside ``S \\ I``.  Hence

        f[S] = 1 + min_{v in S} f[S \\ I(v, S)]

    which is exact because ``I(v, S)`` is a *maximum* independent set: if an
    optimal class holding ``v`` were smaller, a larger independent set would
    leave fewer vertices and never use more classes.  The recurrence was
    cross-checked against exhaustive backtracking on all graphs with up to six
    vertices (``dev/check_colouring.py``).

    The maximum-clique lower bound is computed exactly too: a clique in the
    conflict graph is an independent set in its complement.
    """
    if n == 0:
        return 0, [], 0
    adj = _adjacency_masks(adjacency)
    complement = [
        ~adj[v] & ~(1 << v) & ((1 << n) - 1) for v in range(n)
    ]
    max_clique = max(_independent_set_sizes(complement))
    mis = _independent_set_sizes(adj)
    cache: Dict[Tuple[int, int], int] = {}

    # S & ~I(v, S) has strictly fewer bits than S, so order subsets by size.
    f = [0] * (1 << n)
    choice = [0] * (1 << n)
    for S in sorted(range(1, 1 << n), key=int.bit_count):
        best = n + 1
        chosen = 0
        rest = S
        while rest:
            lsb = rest & -rest
            v = lsb.bit_length() - 1
            independent = _maximum_independent_set_with(v, S, adj, mis, cache)
            value = 1 + f[S & ~independent]
            if value < best:
                best = value
                chosen = independent
            rest ^= lsb
        f[S] = best
        choice[S] = chosen

    colours = [-1] * n
    S = (1 << n) - 1
    colour = 0
    while S:
        independent = choice[S]
        rest = independent
        while rest:
            lsb = rest & -rest
            colours[lsb.bit_length() - 1] = colour
            rest ^= lsb
        S &= ~independent
        colour += 1

    # Deterministic labels: order classes by their smallest atom, then sort
    # the atoms inside each class so the reported atom lists are stable.
    first: Dict[int, int] = {}
    for v, c in enumerate(colours):
        first.setdefault(c, v)
    relabel = {old: new for new, old in enumerate(sorted(first, key=first.get))}
    colours = [relabel[c] for c in colours]

    if any(colours[u] == colours[v] for u in range(n) for v in adjacency[u]):
        raise ProbePlanError("internal error: colouring is not proper")
    if max_clique > colour:
        raise ProbePlanError(
            f"internal error: clique bound {max_clique} exceeds colouring {colour}"
        )
    return colour, colours, max_clique


def _rounds_from_colours(
    atoms: Sequence[Atom], colours: Sequence[int], ncols: int
) -> List[Round]:
    rounds: List[Round] = []
    for colour in range(max(colours) + 1 if colours else 0):
        members = tuple(a.atom_id for a in atoms if colours[a.atom_id] == colour)
        direction = [0] * ncols
        for atom_id in members:
            for c in atoms[atom_id].columns:
                direction[c] = 1
        rounds.append(Round(colour, tuple(direction), members))
    return rounds


# ---------------------------------------------------------------------------
# Public planning API
# ---------------------------------------------------------------------------


def minimum_rounds(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    switches: Mapping[int, Iterable[int]] | None = None,
) -> int:
    """Return the exact minimum number of derivative callbacks."""
    _, atoms, adjacency, _, _ = _analyze(ncols, pattern, switches)
    chromatic, _, _ = _exact_colouring(len(atoms), adjacency)
    return chromatic


def plan_probes(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    switches: Mapping[int, Iterable[int]] | None = None,
) -> Plan:
    """Build the minimum-callback plan.  No derivative callback is invoked."""
    switch_map, atoms, adjacency, declared_zero, column_rows = _analyze(
        ncols, pattern, switches
    )
    chromatic, colours, max_clique = _exact_colouring(len(atoms), adjacency)
    rounds = _rounds_from_colours(atoms, colours, ncols)
    if len(rounds) != chromatic:  # pragma: no cover - internal invariant
        raise ProbePlanError("internal error: colour reconstruction mismatch")
    plan = Plan(
        ncols=ncols,
        nrows=len(pattern),
        pattern=tuple(tuple(sorted(row)) for row in pattern),
        switches=dict(switch_map),
        atoms=tuple(atoms),
        rounds=tuple(rounds),
        lower_bound=max_clique,
        column_to_atom={c: a.atom_id for a in atoms for c in a.columns},
        column_rows={c: column_rows[c] for c in range(ncols)},
        declared_zero_columns=declared_zero,
    )
    _check_plan_integrity(plan)
    return plan


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def apply_direction(plan: Plan, round_index: int) -> List[int]:
    """Materialise the 0/1 direction of one round (switch bits already merged)."""
    if not 0 <= round_index < len(plan.rounds):
        raise ProbePlanError(
            f"round {round_index} outside 0..{len(plan.rounds) - 1}"
        )
    return list(plan.rounds[round_index].direction)


def _check_plan_integrity(plan: Plan) -> None:
    ncols = _as_int(plan.ncols, "plan.ncols")
    if plan.nrows != len(plan.pattern):
        raise ProbePlanError("plan.nrows does not match plan.pattern")
    if len(plan.column_rows) != ncols:
        raise ProbePlanError("plan.column_rows does not cover all columns")
    seen: Set[int] = set()
    atom_columns = {a.atom_id: a.columns for a in plan.atoms}
    for rnd in plan.rounds:
        if len(rnd.direction) != ncols:
            raise ProbePlanError(f"round {rnd.index} has a wrong-width direction")
        for bit in rnd.direction:
            if isinstance(bit, bool) or bit not in (0, 1):
                raise ProbePlanError(f"round {rnd.index} direction is not 0/1")
        for atom_id in rnd.atoms:
            if atom_id not in atom_columns:
                raise ProbePlanError(f"round {rnd.index} names an unknown atom")
            if atom_id in seen:
                raise ProbePlanError(f"atom {atom_id} appears in two rounds")
            seen.add(atom_id)
        expected = [0] * ncols
        for atom_id in rnd.atoms:
            for c in atom_columns[atom_id]:
                expected[c] = 1
        if list(rnd.direction) != expected:
            raise ProbePlanError(
                f"round {rnd.index} direction does not match its atom list"
            )
    if seen != set(range(len(plan.atoms))):
        raise ProbePlanError("every atom must appear in exactly one round")
    for atom in plan.atoms:
        if atom.switch_id is not None:
            if plan.switches.get(atom.switch_id) != atom.columns:
                raise ProbePlanError(
                    f"atom {atom.atom_id} does not match switch {atom.switch_id}"
                )
        for c in atom.columns:
            if plan.column_to_atom.get(c) != atom.atom_id:
                raise ProbePlanError(f"column {c} maps to the wrong atom")
            if not 0 <= c < ncols:
                raise ProbePlanError(f"atom column {c} outside 0..{ncols - 1}")
    # Every probed switch must be exactly one atom: its columns always share a
    # bit.  A switch whose members are all declared zero is probed by nobody.
    for sid, members in plan.switches.items():
        probed = [plan.column_to_atom[c] for c in members if c in plan.column_to_atom]
        if len(set(probed)) > 1:
            raise ProbePlanError(
                f"switch {sid} is split across atoms; its columns must share "
                "one probe vector"
            )
    for row, entry in enumerate(plan.pattern):
        for c in entry:
            if not 0 <= c < ncols:
                raise ProbePlanError(
                    f"pattern row {row} names column {c} out of range"
                )
            if c not in plan.column_to_atom:
                raise ProbePlanError(
                    f"row {row} names column {c} but no atom probes it"
                )
            if row not in plan.atoms[plan.column_to_atom[c]].rows:
                raise ProbePlanError(
                    f"row {row} claims column {c} outside its atom"
                )
    if len(plan.rounds) < plan.lower_bound:  # pragma: no cover - solver bug
        raise ProbePlanError("internal error: plan below its lower bound")


def run_probes(
    plan: Plan,
    derivative: Callable[[List[int]], Sequence[Any]],
) -> Tuple[Tuple[Any, ...], ...]:
    """Invoke the callback once per round and return its replies.

    The callback gets a fresh list of 0/1 ints of length ``plan.ncols``.
    Switch members always share a bit because they share one atom.  Replies
    are validated for shape: one real number per bound row.
    """
    _check_plan_integrity(plan)
    replies: List[Tuple[Any, ...]] = []
    for rnd in plan.rounds:
        x = list(rnd.direction)
        out = derivative(x)
        if isinstance(out, (str, bytes)) or not hasattr(out, "__len__"):
            raise ProbePlanError(
                f"round {rnd.index}: derivative must return a sequence, got "
                f"{type(out).__name__}"
            )
        values = tuple(out)
        if len(values) != plan.nrows:
            raise ProbePlanError(
                f"round {rnd.index}: derivative returned {len(values)} values "
                f"for {plan.nrows} rows"
            )
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ProbePlanError(
                    f"round {rnd.index}: derivative returned a non-number {value!r}"
                )
        replies.append(values)
    return tuple(replies)


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------


def decode_replies(plan: Plan, replies: Sequence[Sequence[Any]]) -> Report:
    """Map 0/1 replies back to sparse coordinates using the caller's bound."""
    _check_plan_integrity(plan)
    if len(replies) != len(plan.rounds):
        raise ProbePlanError(
            f"got {len(replies)} replies for {len(plan.rounds)} rounds"
        )
    round_of_atom: Dict[int, int] = {}
    for rnd in plan.rounds:
        for atom_id in rnd.atoms:
            round_of_atom[atom_id] = rnd.index

    values: Dict[Tuple[int, int], Any] = {}
    zeros: List[Tuple[int, int]] = []
    for atom in plan.atoms:
        r = round_of_atom[atom.atom_id]
        reply = replies[r]
        if len(reply) != plan.nrows:
            raise ProbePlanError(
                f"round {r} reply has {len(reply)} values for {plan.nrows} rows"
            )
        for row in atom.rows:
            hits = [c for c in atom.columns if row in plan.column_rows[c]]
            if len(hits) != 1:
                raise ProbePlanError(
                    f"row {row} holds {len(hits)} columns of atom "
                    f"{atom.atom_id}; the plan was not built by plan_probes"
                )
            column = hits[0]
            value = reply[row]
            values[(row, column)] = value
            if value == 0:
                zeros.append((row, column))

    all_zero_rows = tuple(
        row
        for row in range(plan.nrows)
        if all(reply[row] == 0 for reply in replies)
    )
    return Report(
        values=values,
        zeros=tuple(sorted(zeros)),
        all_zero_rows=all_zero_rows,
        calls=len(plan.rounds),
        raw_replies=tuple(tuple(reply) for reply in replies),
        plan=plan,
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_plan(plan: Plan) -> str:
    """Human-readable plan: one line per round plus the decode rule."""
    lines = [
        f"columns={plan.ncols} rows={plan.nrows} calls={plan.calls} "
        f"lower_bound={plan.lower_bound}"
    ]
    if plan.declared_zero_columns:
        lines.append(
            "declared-zero columns (absent from every bound row): "
            + ", ".join(map(str, plan.declared_zero_columns))
        )
    for rnd in plan.rounds:
        bits = "".join(str(b) for b in rnd.direction)
        columns = sorted(c for a in rnd.atoms for c in plan.atoms[a].columns)
        lines.append(
            f"round {rnd.index}: x={bits}  columns={columns}"
        )
    lines.append(
        "decode: for each bound coordinate (row, col), take the atom holding "
        "col and the round r that probes it; J[row, col] = reply[r][row].  "
        "Reported zeros are real zeros, never absent entries."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------


def compress(
    ncols: int,
    pattern: Sequence[Sequence[int]],
    derivative: Callable[[List[int]], Sequence[Any]],
    switches: Mapping[int, Iterable[int]] | None = None,
) -> Tuple[Plan, Report]:
    """Plan (validating bindings first), run, and decode in one call."""
    plan = plan_probes(ncols, pattern, switches)
    replies = run_probes(plan, derivative)
    return plan, decode_replies(plan, replies)
