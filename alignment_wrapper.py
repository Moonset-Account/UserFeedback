"""Iterative alignment wrapper for collective-communication scheduling.

Training replicas may hold different numbers of variable-length microbatches,
while the communication layer requires every replica to issue collective calls
in the same order.  This module plans one optimization step:

* Each replica contributes an iterable of :class:`Microbatch` items; every
  microbatch declares its communication stages (collective group names, in
  call order) and the number of valid elements counted in the loss.
* A collective group is a named set of replica indices.  The k-th call to a
  group is a single fused event that every member of the group must issue
  exactly once.
* Replicas that run out of real microbatches generate alignment-only *empty
  steps*: padded calls appended after their real calls so that every member
  of a group issues the same number of calls to it.  A replica with empty
  input therefore stays in the schedule until every other replica finishes.
* Groups with disjoint member sets impose no ordering on each other and may
  interleave freely.  Groups sharing at least one member must observe a
  consistent relative order across replicas; if the given call orders make
  that impossible, :class:`AlignmentConflictError` names the groups involved.

The authoritative outputs are, per replica, the ordered real + padded calls
and the total valid elements, plus the fused global call order.  The step /
round views are a presentation layer on top of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "AlignmentConflictError",
    "AlignmentPlan",
    "AlignmentWrapper",
    "Call",
    "Microbatch",
    "ReplicaPlan",
    "Step",
    "align_microbatches",
]

#: Step kinds.
STEP_REAL = "real"
STEP_EMPTY = "empty"


class AlignmentConflictError(Exception):
    """Raised when the given per-replica call orders cannot be aligned.

    Attributes:
        groups: Sorted tuple of collective group names involved in the
            conflicting ordering cycle.
    """

    def __init__(self, groups: Iterable[str]):
        self.groups: Tuple[str, ...] = tuple(sorted(groups))
        super().__init__(
            "conflicting collective call order involving group(s): "
            + ", ".join(self.groups)
        )


@dataclass(frozen=True)
class Microbatch:
    """One microbatch of a replica.

    Attributes:
        stages: Collective group names called by this microbatch, in order.
        valid_elements: Number of elements counted in the loss (>= 0).
        kind: Optional free-form label for the microbatch type.
    """

    stages: Tuple[str, ...] = ()
    valid_elements: int = 0
    kind: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", tuple(self.stages))


@dataclass(frozen=True)
class Call:
    """A single collective call issued by one replica.

    Attributes:
        group: Collective group name.
        padded: True for alignment-only calls generated after the replica
            ran out of real microbatches (empty steps); False for real calls.
        microbatch_index: Index of the source microbatch, or None for padded
            calls.
    """

    group: str
    padded: bool
    microbatch_index: Optional[int]


@dataclass(frozen=True)
class Step:
    """One iterative step of a replica inside the optimization step.

    A real step wraps one microbatch; an empty step is generated after the
    replica is exhausted and only participates in alignment (it may carry
    padded calls, or no calls at all when nothing needs aligning).
    """

    kind: str  # STEP_REAL or STEP_EMPTY
    calls: Tuple[Call, ...]
    microbatch_index: Optional[int]
    valid_elements: int


@dataclass(frozen=True)
class ReplicaPlan:
    """Aligned plan for one replica."""

    calls: Tuple[Call, ...]  # real calls in original order, then padded calls
    steps: Tuple[Step, ...]  # real steps (one per microbatch), then empty steps
    valid_elements: int  # total valid elements; padded calls contribute 0

    @property
    def real_calls(self) -> Tuple[Call, ...]:
        return tuple(c for c in self.calls if not c.padded)

    @property
    def padded_calls(self) -> Tuple[Call, ...]:
        return tuple(c for c in self.calls if c.padded)


@dataclass(frozen=True)
class AlignmentPlan:
    """Aligned plan for one optimization step across all replicas."""

    replicas: Tuple[ReplicaPlan, ...]
    #: Fused collective events (group, occurrence_index) in one valid aligned
    #: order; every replica's own calls form a subsequence of this order.
    global_order: Tuple[Tuple[str, int], ...]

    @property
    def total_valid_elements(self) -> int:
        return sum(r.valid_elements for r in self.replicas)

    @property
    def rounds(self) -> int:
        """Number of iterative rounds; ends only when every replica is done."""
        return max((len(r.steps) for r in self.replicas), default=0)

    def iter_rounds(self) -> Iterator[Tuple[Optional[Step], ...]]:
        """Yield, per round, one step (or None) for each replica.

        Exhausted replicas keep yielding (possibly empty) steps instead of
        leaving early, so no replica can be stuck waiting on a collective.
        """
        for t in range(self.rounds):
            yield tuple(
                r.steps[t] if t < len(r.steps) else None for r in self.replicas
            )


def _validate(group_members: Mapping[str, frozenset], seqs: List[List[Microbatch]]) -> None:
    n = len(seqs)
    for name, members in group_members.items():
        if not name:
            raise ValueError("group name must be non-empty")
        for m in members:
            if not isinstance(m, int) or isinstance(m, bool) or m < 0 or m >= n:
                raise ValueError(
                    f"group {name!r} references invalid replica index {m!r}"
                )
    for r, seq in enumerate(seqs):
        for i, mb in enumerate(seq):
            if not isinstance(mb, Microbatch):
                raise TypeError(
                    f"replica {r} microbatch {i} is not a Microbatch: {mb!r}"
                )
            if mb.valid_elements < 0:
                raise ValueError(
                    f"replica {r} microbatch {i} has negative valid_elements"
                )
            for g in mb.stages:
                if g not in group_members:
                    raise ValueError(
                        f"replica {r} microbatch {i} uses unknown group {g!r}"
                    )
                if r not in group_members[g]:
                    raise ValueError(
                        f"replica {r} is not a member of group {g!r} "
                        f"but microbatch {i} calls it"
                    )


def _distribute(items: List[Call], n_chunks: int) -> List[List[Call]]:
    """Split items into n_chunks contiguous chunks differing in size by <= 1."""
    if n_chunks <= 0:
        return []
    base, rem = divmod(len(items), n_chunks)
    chunks: List[List[Call]] = []
    idx = 0
    for j in range(n_chunks):
        size = base + (1 if j < rem else 0)
        chunks.append(list(items[idx : idx + size]))
        idx += size
    return chunks


def _find_cycle_groups(
    nodes: List[Tuple[str, int]],
    edges: Dict[Tuple[str, int], set],
) -> set:
    """Iterative Tarjan SCC; return group names of events on a cycle."""
    index_of: Dict[Tuple[str, int], int] = {}
    low: Dict[Tuple[str, int], int] = {}
    on_stack: set = set()
    stack: List[Tuple[str, int]] = []
    result: set = set()
    counter = 0
    for root in nodes:
        if root in index_of:
            continue
        index_of[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        work = [(root, iter(sorted(edges[root])))]
        while work:
            node, it = work[-1]
            descended = False
            for nxt in it:
                if nxt not in index_of:
                    index_of[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(edges[nxt]))))
                    descended = True
                    break
                elif nxt in on_stack:
                    low[node] = min(low[node], index_of[nxt])
            if descended:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index_of[node]:
                scc = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    scc.append(w)
                    if w == node:
                        break
                if len(scc) > 1 or (len(scc) == 1 and scc[0] in edges[scc[0]]):
                    for ev in scc:
                        result.add(ev[0])
    return result


def align_microbatches(
    groups: Mapping[str, Iterable[int]],
    replica_sequences: Sequence[Iterable[Microbatch]],
) -> AlignmentPlan:
    """Align one optimization step across replicas.

    Args:
        groups: Mapping of collective group name -> member replica indices.
        replica_sequences: One iterable of :class:`Microbatch` per replica
            (generators are accepted; each is consumed once).

    Returns:
        An :class:`AlignmentPlan` with per-replica real + padded calls, valid
        element totals, and the fused global call order.

    Raises:
        AlignmentConflictError: If the given call orders cannot be aligned;
            ``exc.groups`` names the groups involved in the conflict.
        ValueError/TypeError: On malformed input.
    """
    group_members: Dict[str, frozenset] = {
        str(name): frozenset(members) for name, members in groups.items()
    }
    seqs: List[List[Microbatch]] = [list(seq) for seq in replica_sequences]
    n = len(seqs)
    _validate(group_members, seqs)

    # Flatten each replica's real calls: (group, microbatch_index).
    real_calls: List[List[Tuple[str, int]]] = []
    for seq in seqs:
        flat: List[Tuple[str, int]] = []
        for i, mb in enumerate(seq):
            for g in mb.stages:
                flat.append((g, i))
        real_calls.append(flat)

    # Real events per replica: (group, occurrence_index) with 1-based
    # per-replica occurrence numbers.
    real_events: List[List[Tuple[str, int]]] = []
    real_count: List[Dict[str, int]] = []
    for r in range(n):
        events: List[Tuple[str, int]] = []
        counter: Dict[str, int] = {}
        for g, _ in real_calls[r]:
            counter[g] = counter.get(g, 0) + 1
            events.append((g, counter[g]))
        real_events.append(events)
        real_count.append(counter)

    # Every member of a group must issue the same number of calls to it;
    # members with fewer real calls pad the deficit after exhaustion.
    target: Dict[str, int] = {}
    for g, members in group_members.items():
        target[g] = max((real_count[m].get(g, 0) for m in members), default=0)

    members_of: Dict[str, List[int]] = {
        g: sorted(members) for g, members in group_members.items()
    }
    # Next padded occurrence index per replica per group (members only).
    pad_next: List[Dict[str, int]] = []
    for r in range(n):
        pad_next.append(
            {
                g: real_count[r].get(g, 0) + 1
                for g, members in group_members.items()
                if r in members
            }
        )

    emitted: Dict[str, int] = {g: 0 for g in group_members}
    total_events = sum(target.values())
    real_pos = [0] * n
    global_order: List[Tuple[str, int]] = []
    recorded: List[List[Call]] = [[] for _ in range(n)]

    def eligible(g: str, k: int) -> bool:
        """True iff every member's next pending participation is event (g, k)."""
        for m in members_of[g]:
            if real_pos[m] < len(real_events[m]):
                if real_events[m][real_pos[m]] != (g, k):
                    return False
            else:
                if pad_next[m].get(g) != k:
                    return False
        return True

    def emit(g: str, k: int) -> None:
        emitted[g] = k
        global_order.append((g, k))
        for m in members_of[g]:
            if real_pos[m] < len(real_events[m]):
                _, mb_idx = real_calls[m][real_pos[m]]
                recorded[m].append(Call(group=g, padded=False, microbatch_index=mb_idx))
                real_pos[m] += 1
            else:
                recorded[m].append(Call(group=g, padded=True, microbatch_index=None))
                pad_next[m][g] += 1

    # Greedy event emission.  Eligibility is monotone (emitting an event only
    # advances member positions), so the emittable fixpoint is unique and the
    # greedy order is complete: anything left over is genuinely conflicting.
    while len(global_order) < total_events:
        progressed = False
        for g in sorted(group_members):
            k = emitted[g] + 1
            if k > target[g]:
                continue
            if eligible(g, k):
                emit(g, k)
                progressed = True
                break
        if not progressed:
            raise AlignmentConflictError(
                _conflict_groups(
                    group_members, real_events, real_pos, pad_next, emitted, target
                )
            )

    # ---- build per-replica plans (steps / rounds are a presentation view) ----
    max_len = max((len(s) for s in seqs), default=0)
    replica_plans: List[ReplicaPlan] = []
    for r in range(n):
        n_r = len(seqs[r])
        calls_r = tuple(recorded[r])
        pads_r = [c for c in calls_r if c.padded]

        steps: List[Step] = []
        for i, mb in enumerate(seqs[r]):
            mb_calls = tuple(
                Call(group=g, padded=False, microbatch_index=i) for g in mb.stages
            )
            steps.append(
                Step(
                    kind=STEP_REAL,
                    calls=mb_calls,
                    microbatch_index=i,
                    valid_elements=mb.valid_elements,
                )
            )
        # Empty steps: one per missing microbatch slot relative to the longest
        # replica (at least one when padding is needed); padded calls are
        # distributed across them in order.
        n_empty = max(max_len - n_r, 1 if pads_r else 0)
        for chunk in _distribute(pads_r, n_empty):
            steps.append(
                Step(kind=STEP_EMPTY, calls=tuple(chunk), microbatch_index=None,
                     valid_elements=0)
            )

        replica_plans.append(
            ReplicaPlan(
                calls=calls_r,
                steps=tuple(steps),
                valid_elements=sum(mb.valid_elements for mb in seqs[r]),
            )
        )

    return AlignmentPlan(
        replicas=tuple(replica_plans),
        global_order=tuple(global_order),
    )


def _conflict_groups(
    group_members: Mapping[str, frozenset],
    real_events: List[List[Tuple[str, int]]],
    real_pos: List[int],
    pad_next: List[Dict[str, int]],
    emitted: Dict[str, int],
    target: Dict[str, int],
) -> set:
    """Identify the groups involved in the unalignable ordering cycle."""
    remaining = [
        (g, k)
        for g in group_members
        for k in range(emitted[g] + 1, target[g] + 1)
    ]
    node_set = set(remaining)
    edges: Dict[Tuple[str, int], set] = {node: set() for node in remaining}

    for r in range(len(real_events)):
        # Remaining real calls of this replica keep their relative order.
        prev: Optional[Tuple[str, int]] = None
        for i in range(real_pos[r], len(real_events[r])):
            ev = real_events[r][i]
            if ev in node_set:
                if prev is not None:
                    edges[prev].add(ev)
                prev = ev
        # Padded calls are generated only after exhaustion, i.e. after all of
        # this replica's remaining real calls.
        if prev is not None:
            for g, nxt in pad_next[r].items():
                for k in range(max(nxt, emitted[g] + 1), target[g] + 1):
                    ev = (g, k)
                    if ev in node_set:
                        edges[prev].add(ev)

    # Occurrences of the same group are strictly ordered.
    for g in group_members:
        for k in range(max(emitted[g] + 1, 1), target[g]):
            a, b = (g, k), (g, k + 1)
            if a in node_set and b in node_set:
                edges[a].add(b)

    groups = _find_cycle_groups(remaining, edges)
    if not groups:  # defensive fallback; a deadlock always implies a cycle
        groups = {g for g, _ in remaining}
    return groups


class AlignmentWrapper:
    """Iterative wrapper aligning one optimization step across replicas.

    Args:
        groups: Mapping of collective group name -> member replica indices.
        replica_sequences: One iterable of :class:`Microbatch` per replica;
            iterables are read step by step and consumed once, on first use.

    Iterating the wrapper yields per-round tuples of per-replica steps (see
    :meth:`AlignmentPlan.iter_rounds`); iteration ends only after every
    replica, including empty-input ones, has completed the optimization step.
    """

    def __init__(
        self,
        groups: Mapping[str, Iterable[int]],
        replica_sequences: Sequence[Iterable[Microbatch]],
    ) -> None:
        self._groups = groups
        self._sequences = replica_sequences
        self._plan: Optional[AlignmentPlan] = None

    def plan(self) -> AlignmentPlan:
        """Compute (once, then cached) the alignment plan."""
        if self._plan is None:
            self._plan = align_microbatches(self._groups, self._sequences)
        return self._plan

    def __iter__(self) -> Iterator[Tuple[Optional[Step], ...]]:
        return self.plan().iter_rounds()
