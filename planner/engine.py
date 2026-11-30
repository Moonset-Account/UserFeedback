"""Trajectory search engine.

Two inference nodes, each with two compute slots, plus one bidirectional
shared link that can carry a single transfer per time slot.  All durations
are integer slots on a half-open ``[start, finish)`` axis.

The engine offers two solvers over the same state machinery:

* :meth:`Engine.solve`  -- exhaustive event-driven branch-and-bound DFS with
  canonical state memoization; returns the earliest-finishing legal
  trajectory or ``None`` when none fits the horizon.
* :meth:`Engine.greedy` -- a deterministic legal baseline that always starts
  the most "reusable" pending transfer first; used as the control in the
  counterexample where greedily feeding the public tensor blocks the
  critical path.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .model import (
    NODES,
    SLOTS_PER_NODE,
    Problem,
    StepSpec,
    WeightSpec,
)

WEIGHT_PREFIX = "w:"
TENSOR_PREFIX = "t:"


def weight_label(name: str, version: str, precision: str) -> str:
    return f"{WEIGHT_PREFIX}{name}|{version}|{precision}"


def tensor_label(step_id: str) -> str:
    return f"{TENSOR_PREFIX}{step_id}"


@dataclass(frozen=True)
class Activity:
    """Something that occupies a compute slot for a contiguous interval."""

    activity_id: str
    kind: str  # "step" or "fusion"
    node: int
    duration: int
    workspace: int
    weight_labels: Tuple[str, ...]
    external_tensors: Tuple[str, ...]
    members: Tuple[str, ...]


@dataclass
class Segment:
    """A committed compute interval in a concrete trajectory."""

    activity_id: str
    kind: str
    node: int
    slot: int
    start: int
    finish: int
    workspace: int
    members: Tuple[str, ...]
    weight_labels: Tuple[str, ...]
    external_tensors: Tuple[str, ...]


@dataclass
class Transfer:
    """A committed single-link transfer interval."""

    label: str
    kind: str  # "weight" or "tensor"
    source: int
    target: int
    start: int
    finish: int
    size: int


class Engine:
    def __init__(self, problem: Problem) -> None:
        self.p = problem
        self._build_static()
        self.reset()

    # ------------------------------------------------------------------ #
    # Static indexing
    # ------------------------------------------------------------------ #
    def _build_static(self) -> None:
        p = self.p
        self.step_by_id: Dict[str, StepSpec] = {s.step_id: s for s in p.steps}
        self.weight_by_label: Dict[str, WeightSpec] = {
            weight_label(w.name, w.version, w.precision): w for w in p.weights
        }
        self.activity_of_step: Dict[str, Activity] = {}
        self.activities: List[Activity] = []
        fused_steps: Set[str] = set()
        for f in p.fusions:
            fused_steps.update(f.members)

        for s in p.steps:
            if s.step_id in fused_steps:
                continue
            act = Activity(
                activity_id=s.step_id,
                kind="step",
                node=s.node,
                duration=s.duration,
                workspace=s.workspace,
                weight_labels=tuple(
                    weight_label(r.name, r.version, r.precision) for r in s.requires
                ),
                external_tensors=tuple(tensor_label(d) for d in s.deps),
                members=(s.step_id,),
            )
            self.activities.append(act)
            self.activity_of_step[s.step_id] = act

        for idx, f in enumerate(p.fusions):
            members = f.members
            node = self.step_by_id[members[0]].node
            member_set = set(members)
            ext: List[str] = []
            wl: List[str] = []
            duration = 0
            workspace = f.workspace
            for m in members:
                s = self.step_by_id[m]
                duration += s.duration
                workspace += s.workspace
                for r in s.requires:
                    lab = weight_label(r.name, r.version, r.precision)
                    if lab not in wl:
                        wl.append(lab)
                for d in s.deps:
                    if d not in member_set:  # internal fusion edges are not materialized
                        lab = tensor_label(d)
                        if lab not in ext:
                            ext.append(lab)
            act = Activity(
                activity_id=f"fusion{idx}:{'>'.join(members)}",
                kind="fusion",
                node=node,
                duration=duration,
                workspace=workspace,
                weight_labels=tuple(wl),
                external_tensors=tuple(ext),
                members=tuple(members),
            )
            self.activities.append(act)
            for m in members:
                self.activity_of_step[m] = act

        # Consumers of every produced activation tensor, split by node.
        self.tensor_consumers: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {}
        for s in p.steps:
            self.tensor_consumers[tensor_label(s.step_id)] = ([], [])
        for s in p.steps:
            for d in s.deps:
                lab = tensor_label(d)
                self.tensor_consumers[lab][s.node].append(s.step_id)  # type: ignore[index]
        self.tensor_consumers = {
            lab: (tuple(c[0]), tuple(c[1]))
            for lab, c in self.tensor_consumers.items()  # type: ignore[arg-type]
        }
        self.tensor_producer: Dict[str, str] = {
            tensor_label(s.step_id): s.step_id for s in p.steps
        }
        self.tensor_size: Dict[str, int] = {
            tensor_label(s.step_id): s.output_size for s in p.steps
        }
        # Activities that need each weight / tensor label.
        self.weight_needers: Dict[str, List[str]] = {}
        self.tensor_needers: Dict[str, List[str]] = {}
        for act in self.activities:
            for lab in act.weight_labels:
                self.weight_needers.setdefault(lab, []).append(act.activity_id)
            for lab in act.external_tensors:
                self.tensor_needers.setdefault(lab, []).append(act.activity_id)
        self.activity_by_id = {a.activity_id: a for a in self.activities}

    # ------------------------------------------------------------------ #
    # Mutable runtime state
    # ------------------------------------------------------------------ #
    def reset(self) -> None:
        self.t = 0
        self.busy: List[List[Tuple[int, int]]] = [[], []]  # per node: (finish, slot)
        self.completed: Set[str] = set()                  # step ids
        # Weight residency / scheduling, keyed by weight label.
        self.weight_arrivals: Dict[str, Set[int]] = {}
        self.weight_inflight: Dict[str, Tuple[int, int]] = {}
        for lab, w in self.weight_by_label.items():
            self.weight_arrivals[lab] = {w.home_node}
            self.weight_inflight[lab] = ()  # type: ignore[assignment]
        # Activation copies: label -> node -> remaining consumer count.
        self.copies_remaining: Dict[str, Dict[int, int]] = {}
        self.copies_start: Dict[str, Dict[int, int]] = {}
        self.copies_inflight: Dict[str, Set[int]] = {}
        # (label, node) pairs that already hold a delivered copy, even after
        # the last consumer released it; prevents re-transfer of dead tensors.
        self.copies_delivered: Set[Tuple[str, int]] = set()
        self.running: Dict[str, Tuple[int, int, int]] = {}  # activity -> (start, finish, slot)
        self.segments: List[Segment] = []
        self.transfers: List[Transfer] = []
        self.link_busy_until = 0
        self.inflight_transfer: Optional[Transfer] = None
        self.undo_log: List[Callable[[], None]] = []

    def _undo(self, action: Callable[[], None]) -> None:
        self.undo_log.append(action)

    # ------------------------------------------------------------------ #
    # Commit primitives (each registers an undo action)
    # ------------------------------------------------------------------ #
    def start_activity(self, act: Activity, start: int) -> None:
        free_slots = [i for i in range(SLOTS_PER_NODE) if all(s != i for _, s in self.busy[act.node])]
        if not free_slots:
            raise RuntimeError(f"no free compute slot on node {act.node}")
        slot = free_slots[0]
        finish = start + act.duration
        entry = (finish, slot)
        self.busy[act.node].append(entry)
        self.running[act.activity_id] = (start, finish, slot)
        self.segments.append(
            Segment(
                activity_id=act.activity_id,
                kind=act.kind,
                node=act.node,
                slot=slot,
                start=start,
                finish=finish,
                workspace=act.workspace,
                members=act.members,
                weight_labels=act.weight_labels,
                external_tensors=act.external_tensors,
            )
        )

        seg_ref = self.segments[-1]

        def revert(n: int = act.node, a: str = act.activity_id, e: Tuple[int, int] = entry, seg: Segment = seg_ref) -> None:
            # Identity removal: nested branches can interleave appends on the
            # same busy list / segment list, so a LIFO pop would remove the
            # wrong entry.
            self.busy[n].remove(e)
            self.running.pop(a)
            self.segments.remove(seg)

        self._undo(revert)
        # Read-side retention: consume one local copy per external tensor.
        for lab in act.external_tensors:
            before = self.copies_remaining[lab][act.node]
            self.copies_remaining[lab][act.node] = before - 1
            self._undo(
                lambda lab=lab, n=act.node, b=before: self.copies_remaining[lab].__setitem__(n, b)
            )

    def start_transfer(self, label: str, kind: str, target: int, start: int) -> Transfer:
        if kind == "weight":
            source = min(self.weight_arrivals[label])
            size = self.weight_by_label[label].size
            self.weight_inflight[label] = (target, start + self.p.link_time)
            self._undo(lambda lab=label: self.weight_inflight.__setitem__(lab, ()))
        else:
            source = self.step_by_id[self.tensor_producer[label]].node
            size = self.tensor_size[label]
            self.copies_inflight.setdefault(label, set()).add(target)
            self._undo(lambda lab=label, n=target: self.copies_inflight[lab].discard(n))
        finish = start + self.p.link_time
        tr = Transfer(label, kind, source, target, start, finish, size)
        self.transfers.append(tr)
        prev_inflight = self.inflight_transfer
        prev_link_until = self.link_busy_until
        self.inflight_transfer = tr
        self.link_busy_until = finish

        def revert() -> None:
            self.transfers.remove(tr)
            self.inflight_transfer = prev_inflight
            self.link_busy_until = prev_link_until

        self._undo(revert)
        return tr

    # ------------------------------------------------------------------ #
    # Event processing
    # ------------------------------------------------------------------ #
    def advance(self, to_time: int) -> None:
        """Process every completion event in ``(self.t, to_time]``."""
        while True:
            transfer_done = (
                self.inflight_transfer is not None and self.inflight_transfer.finish <= to_time
            )
            compute_events = [
                f
                for n in range(NODES)
                for (f, _) in self.busy[n]
                if f <= to_time
            ]
            if not transfer_done and not compute_events:
                break
            candidates = []
            if transfer_done:
                candidates.append(self.inflight_transfer.finish)  # type: ignore[union-attr]
            candidates.extend(compute_events)
            t_event = min(candidates)
            self.t = t_event

            if self.inflight_transfer is not None and self.inflight_transfer.finish == t_event:
                tr = self.inflight_transfer
                if tr.kind == "weight":
                    held = set(self.weight_arrivals[tr.label])
                    self.weight_arrivals[tr.label].add(tr.target)
                    self.weight_inflight[tr.label] = ()
                    self._undo(
                        lambda lab=tr.label, h=held, tr=tr: (
                            self.weight_arrivals.__setitem__(lab, set(h)),
                            self.weight_inflight.__setitem__(lab, (tr.target, tr.finish)),
                        )
                    )
                else:
                    cons = self.tensor_consumers[tr.label]
                    remaining = len(cons[tr.target])
                    self.copies_remaining.setdefault(tr.label, {})[tr.target] = remaining
                    self.copies_start.setdefault(tr.label, {})[tr.target] = tr.finish
                    self.copies_inflight.setdefault(tr.label, set()).discard(tr.target)
                    self.copies_delivered.add((tr.label, tr.target))
                    self._undo(
                        lambda lab=tr.label, n=tr.target: (
                            self.copies_remaining[lab].pop(n, None),
                            self.copies_start[lab].pop(n, None),
                            self.copies_inflight.setdefault(lab, set()).add(n),
                            self.copies_delivered.discard((lab, n)),
                        )
                    )
                self.inflight_transfer = None
                self._undo(lambda tr=tr: self.__dict__.__setitem__("inflight_transfer", tr))

            ending = [
                (n, slot)
                for n in range(NODES)
                for (f, slot) in list(self.busy[n])
                if f == t_event
            ]
            for n, slot in ending:
                # Match by node too: both nodes can finish an activity at the
                # same (time, slot-index), and slot numbers repeat per node.
                act_id = next(
                    a
                    for a, (st, f, sl) in self.running.items()
                    if f == t_event and sl == slot and self.activity_by_id[a].node == n
                )
                act = self.activity_by_id[act_id]
                self.busy[n].remove((t_event, slot))
                self._undo(lambda n=n, e=(t_event, slot): self.busy[n].append(e))
                self.running.pop(act_id)
                self._undo(
                    lambda a=act_id, st=t_event - act.duration, sl=slot:
                    self.running.__setitem__(a, (st, t_event, sl))
                )
                for m in act.members:
                    self.completed.add(m)
                    self._undo(lambda m=m: self.completed.discard(m))
                # Producer side: create the local activation copy if external
                # consumers (on either node) exist.
                for m in act.members:
                    lab = tensor_label(m)
                    cons = self.tensor_consumers[lab]
                    local_need = len(cons[n])
                    if local_need:
                        self.copies_remaining.setdefault(lab, {})[n] = local_need
                        self.copies_start.setdefault(lab, {})[n] = t_event
                        self.copies_delivered.add((lab, n))
                        self._undo(
                            lambda lab=lab, nn=n: (
                                self.copies_remaining[lab].pop(nn, None),
                                self.copies_start[lab].pop(nn, None),
                                self.copies_delivered.discard((lab, nn)),
                            )
                        )

    def next_event(self) -> Optional[int]:
        times = [f for n in range(NODES) for (f, _) in self.busy[n]]
        if self.inflight_transfer is not None:
            times.append(self.inflight_transfer.finish)
        return min(times) if times else None

    # ------------------------------------------------------------------ #
    # Exact memory gate (delta timeline; releases for unscheduled consumers
    # are assumed at the earliest legal slot, which never under-counts peak)
    # ------------------------------------------------------------------ #
    def _finish_of(self, step_id: str) -> Optional[int]:
        act_id = self.activity_of_step[step_id].activity_id
        if step_id in self.completed:
            for seg in self.segments:
                if act_id == seg.activity_id:
                    return seg.finish
            return None
        if act_id in self.running:
            return self.running[act_id][1]
        return None

    def memory_feasible(
        self,
        extra_intervals: Optional[Dict[int, List[Tuple[int, int, int]]]] = None,
    ) -> bool:
        """Rebuild the full occupancy delta arrays and test both caps."""
        H = self.p.horizon
        deltas = [[0] * (H + 2) for _ in range(NODES)]

        def add(node: int, start: int, finish: int, size: int) -> None:
            if size == 0 or finish <= start:
                return
            deltas[node][start] += size
            deltas[node][finish] -= size

        # Permanent weight residency.
        for lab, w in self.weight_by_label.items():
            inf = self.weight_inflight[lab]
            if inf:
                target, finish = inf
                add(target, finish, H + 1, w.size)
            for n in self.weight_arrivals[lab]:
                add(n, 0, H + 1, w.size)

        scheduled_finish: Dict[str, Optional[int]] = {
            sid: self._finish_of(sid) for sid in self.step_by_id
        }

        # Activation copies: retain at the reader until its last consumer finishes.
        for lab, per_node in self.copies_remaining.items():
            size = self.tensor_size[lab]
            cons = self.tensor_consumers[lab]
            for n, _remaining in per_node.items():
                start = self.copies_start[lab][n]
                releases = [
                    scheduled_finish[c]
                    if scheduled_finish[c] is not None
                    else self.t + 1
                    for c in cons[n]
                ]
                end = max(releases) if releases else start
                add(n, start, max(end, start), size)
        for lab, nodes in self.copies_inflight.items():
            size = self.tensor_size[lab]
            cons = self.tensor_consumers[lab]
            for n in nodes:
                releases = [
                    scheduled_finish[c]
                    if scheduled_finish[c] is not None
                    else self.t + 1
                    for c in cons[n]
                ]
                end = max(releases) if releases else self.t + 1
                tr_finish = next(
                    (tr.finish for tr in self.transfers if tr.label == lab and tr.target == n),
                    self.t + 1,
                )
                add(n, tr_finish, max(end, tr_finish), size)

        # Running workspaces.  Completed activities no longer occupy memory,
        # so the gate is fully determined by the Markovian runtime state.
        for act_id, (st, fn, _slot) in self.running.items():
            act = self.activity_by_id[act_id]
            add(act.node, st, fn, act.workspace)

        if extra_intervals:
            for n, ranges in extra_intervals.items():
                for st, fn, sz in ranges:
                    add(n, st, fn, sz)

        for n in range(NODES):
            level = 0
            for t in range(H + 1):
                level += deltas[n][t]
                if level > self.p.node_memory[n]:
                    return False
        return True

    # ------------------------------------------------------------------ #
    # Start gating
    # ------------------------------------------------------------------ #
    def can_start(
        self,
        act: Activity,
        start: int,
        extra: Optional[Dict[int, List[Tuple[int, int, int]]]] = None,
    ) -> bool:
        if start + act.duration > self.p.horizon:
            return False
        if len(self.busy[act.node]) >= SLOTS_PER_NODE:
            return False
        for m in act.members:
            if m in self.completed:
                return False
            owner = self.activity_of_step[m].activity_id
            if owner in self.running:
                return False
        for d in act.external_tensors:
            node_map = self.copies_remaining.get(d)
            if not node_map or node_map.get(act.node, 0) <= 0:
                return False
        for lab in act.weight_labels:
            if act.node not in self.weight_arrivals[lab]:
                return False
        intervals: Dict[int, List[Tuple[int, int, int]]] = {0: [], 1: []}
        if extra:
            for n, ranges in extra.items():
                intervals[n].extend(ranges)
        intervals[act.node].append((start, start + act.duration, act.workspace))
        return self.memory_feasible(intervals)

    # ------------------------------------------------------------------ #
    # Transfer candidates
    # ------------------------------------------------------------------ #
    def transfer_candidates(self, start: int) -> List[Tuple[str, str, int]]:
        """Return ``(label, kind, target)`` tuples that can leave at ``start``."""
        out: List[Tuple[str, str, int]] = []
        finish = start + self.p.link_time
        if finish > self.p.horizon:
            return out
        for lab in self.weight_by_label:
            if self.weight_inflight[lab]:
                continue
            held = self.weight_arrivals[lab]
            if len(held) == NODES:
                continue
            target = 1 - min(held)
            w = self.weight_by_label[lab]
            extra = {target: [(finish, self.p.horizon + 1, w.size)]}
            if self.memory_feasible(extra):
                out.append((lab, "weight", target))
        for lab, cons in self.tensor_consumers.items():
            producer = self.tensor_producer[lab]
            if producer not in self.completed:
                continue
            source = self.step_by_id[producer].node
            for target in range(NODES):
                if target == source or not cons[target]:
                    continue
                if (lab, target) in self.copies_delivered:
                    continue
                if target in self.copies_inflight.get(lab, set()):
                    continue
                size = self.tensor_size[lab]
                extra = {target: [(finish, max(finish, start + 1), size)]}
                if self.memory_feasible(extra):
                    out.append((lab, "tensor", target))
        return out

    def _startable_activities(self, start: int) -> List[Activity]:
        res = []
        for act in self.activities:
            if any(m in self.completed for m in act.members):
                continue
            if act.activity_id in self.running:
                continue
            if self.can_start(act, start):
                res.append(act)
        return res

    @staticmethod
    def _subsets(
        acts: Sequence[Activity],
        busy: Optional[List[List[Tuple[int, int]]]] = None,
    ) -> List[Tuple[Activity, ...]]:
        used = [len(b) for b in busy] if busy is not None else [0, 0]
        res: List[Tuple[Activity, ...]] = [()]
        for r in range(1, len(acts) + 1):
            for combo in combinations(acts, r):
                # Respect slots already occupied by running activities plus
                # the slots this combination would take on each node.
                per_node = [used[0], used[1]]
                ok = True
                for a in combo:
                    per_node[a.node] += 1
                    if per_node[a.node] > SLOTS_PER_NODE:
                        ok = False
                        break
                if not ok:
                    continue
                res.append(combo)
        # Larger sets first to find a good bound quickly.
        res.sort(
            key=lambda c: (
                -len(c),
                tuple(sorted(a.activity_id for a in c)),
            )
        )
        return res

    # ------------------------------------------------------------------ #
    # Exhaustive solver
    # ------------------------------------------------------------------ #
    def solve(self) -> Optional[dict]:
        self.reset()
        self.best_finish: Optional[int] = None
        self.best_snapshot: Optional[dict] = None
        # Dominance memo: residency/runtime state -> earliest time it was
        # reached.  Future legality depends only on the current residency,
        # copies, running activities and link state -- never on the order of
        # past transfers -- so a later arrival at the same state is dominated
        # and can be pruned without losing the optimum.
        self.memo: Dict[tuple, int] = {}
        self.nodes_explored = 0
        self._dfs()
        if self.best_snapshot is None:
            return None
        return self._pack(self.best_snapshot)

    def _dfs(self) -> None:
        """Exhaustive decision at the current time.

        The state is always *quiescent* on entry (all events at ``self.t``
        have been processed).  Four kinds of legal actions are branched over:
        compute sets, compute sets plus one link transfer, a pure link
        transfer, and idle waiting until the next completion event.
        """
        self.nodes_explored += 1
        if len(self.completed) == len(self.step_by_id):
            finish = max((s.finish for s in self.segments), default=0)
            if self.best_finish is None or finish < self.best_finish:
                self.best_finish = finish
                self.best_snapshot = self._snapshot()
            return

        start = self.t
        if start >= self.p.horizon:
            return
        if self.best_finish is not None and self._lower_bound() >= self.best_finish:
            return

        key = self._state_key()
        prior = self.memo.get(key)
        if prior is not None and prior <= start:
            # An identical residency/runtime state was reached no later via
            # another history; every continuation available here was already
            # explored from there with an equal or better time budget.
            return
        self.memo[key] = start

        startable = self._startable_activities(start)
        subsets = self._subsets(startable, self.busy)
        link_free = self.inflight_transfer is None and start >= self.link_busy_until
        candidates = self.transfer_candidates(start) if link_free else []
        # Ordering heuristic only; completeness relies on the full branching.
        candidates.sort(key=lambda c: (c[1] != "tensor", c[0], c[2]))

        branched = False
        for combo in subsets:
            extra: Dict[int, List[Tuple[int, int, int]]] = {0: [], 1: []}
            for act in combo:
                extra[act.node].append((start, start + act.duration, act.workspace))
            if not self.memory_feasible(extra):
                continue
            log_len = len(self.undo_log)
            for act in combo:
                self.start_activity(act, start)
            if combo:
                # Option A: compute set with no new transfer.
                self._after_decision()
                branched = True
                if self.best_finish is not None and self.best_finish <= self._lower_bound():
                    self._rollback(log_len)
                    return
                # Option B: compute set plus one transfer.  The empty-combo
                # transfer case is owned exclusively by Option C below,
                # otherwise the two branches create the identical successor
                # and memoization would swallow one of them.
                for lab, kind, target in candidates:
                    log_len2 = len(self.undo_log)
                    self.start_transfer(lab, kind, target, start)
                    self._after_decision()
                    branched = True
                    self._rollback(log_len2)
                    if self.best_finish is not None and self.best_finish <= self._lower_bound():
                        self._rollback(log_len)
                        return
            self._rollback(log_len)

        # Option C: use the link without starting any compute.
        if link_free:
            for lab, kind, target in candidates:
                log_len = len(self.undo_log)
                self.start_transfer(lab, kind, target, start)
                self._after_decision()
                branched = True
                self._rollback(log_len)
                if self.best_finish is not None and self.best_finish <= self._lower_bound():
                    return

        # The empty combo itself is handled here: idle wait while events are
        # pending, or a deadlock leaf when nothing can move.
        if not branched and (self.running or self.inflight_transfer is not None):
            nxt2 = self.next_event()
            if nxt2 is not None and nxt2 > start:
                log_len = len(self.undo_log)
                self.advance(nxt2)
                self._dfs()
                self._rollback(log_len)
                self.t = start

    def _after_decision(self) -> None:
        """Advance to the next quiescent event point and recurse.

        The caller commits an action at time ``self.t``; we must return with
        ``self.t`` restored to that decision time, because sibling branches
        reuse the same pre-decision state.
        """
        decision_time = self.t
        nxt = self.next_event()
        if nxt is None:
            self._dfs()
            return
        log_len = len(self.undo_log)
        self.advance(nxt)
        self._dfs()
        self._rollback(log_len)
        self.t = decision_time

    def _lower_bound(self) -> int:
        """Admissible lower bound on the final makespan from this state."""
        if len(self.completed) == len(self.step_by_id):
            return max((s.finish for s in self.segments), default=0)

        # Forward longest path (in durations) over the remaining step DAG.
        succ_of: Dict[str, List[str]] = {s.step_id: [] for s in self.p.steps}
        for s in self.p.steps:
            for d in s.deps:
                succ_of[d].append(s.step_id)
        fmemo: Dict[str, int] = {}

        def forward(sid: str) -> int:
            if sid in fmemo:
                return fmemo[sid]
            if sid in self.completed:
                fmemo[sid] = 0
                return 0
            act = self.activity_of_step[sid]
            if act.activity_id in self.running:
                own = self.running[act.activity_id][1] - self.t
            else:
                own = self.step_by_id[sid].duration
            best = own + max(
                (forward(x) for x in succ_of[sid] if x not in self.completed),
                default=0,
            )
            fmemo[sid] = best
            return best

        chain_bound = self.t + max(
            (forward(sid) for sid in self.step_by_id if sid not in self.completed),
            default=0,
        )

        # Required transfers not yet completed, serialized on the single link.
        pending_transfer_slots = 0
        for lab, arrivals in self.weight_arrivals.items():
            inf = self.weight_inflight[lab]
            need_nodes = {
                self.step_by_id[sid].node
                for act_id in self.weight_needers.get(lab, ())
                for sid in self.activity_by_id[act_id].members
                if sid not in self.completed
            }
            for n in need_nodes:
                if n in arrivals:
                    continue
                if inf and inf[0] == n:
                    continue  # already in flight, counted via link_busy_until
                pending_transfer_slots += self.p.link_time
        for lab, cons in self.tensor_consumers.items():
            producer = self.tensor_producer[lab]
            producer_done_or_running = (
                producer in self.completed
                or self.activity_of_step[producer].activity_id in self.running
            )
            if not producer_done_or_running:
                continue
            src = self.step_by_id[producer].node
            for n in range(NODES):
                if n == src or not cons[n]:
                    continue
                if (lab, n) in self.copies_delivered or n in self.copies_inflight.get(lab, set()):
                    continue
                if any(c not in self.completed for c in cons[n]):
                    pending_transfer_slots += self.p.link_time
        link_busy_remaining = (
            max(0, self.link_busy_until - self.t) if self.inflight_transfer else 0
        )
        link_bound = self.t + link_busy_remaining + pending_transfer_slots

        # Per-node remaining compute work spread over the two slots, plus the
        # finish already committed by running activities.
        work = [0, 0]
        for sid, s in self.step_by_id.items():
            if sid in self.completed:
                continue
            if self.activity_of_step[sid].activity_id in self.running:
                continue
            work[s.node] += s.duration
        running_bound = max(
            (fn for (_st, fn, _sl) in self.running.values()), default=self.t
        )
        slot_bound = max(
            [running_bound]
            + [self.t + -(-work[n] // SLOTS_PER_NODE) for n in range(NODES)]
        )
        return max(chain_bound, link_bound, slot_bound)

    def _rollback(self, log_len: int) -> None:
        while len(self.undo_log) > log_len:
            self.undo_log.pop()()

    def _state_key(self) -> tuple:
        """Canonical Markovian key of the quiescent decision state.

        Everything that constrains future decisions is included: completed
        steps, running activities with their finish times, weight residency
        and in-flight transfers, activation copy retention / in-flight copies
        / delivered set, and link availability.  Committed segment history is
        deliberately excluded: the dominance memo keeps only the earliest
        arrival at each such state.
        """
        busy_key = (
            tuple(sorted(self.busy[0])),
            tuple(sorted(self.busy[1])),
        )
        weights_key = tuple(
            sorted(
                (lab, tuple(sorted(self.weight_arrivals[lab])), self.weight_inflight[lab])
                for lab in self.weight_by_label
            )
        )
        copies_key = tuple(
            sorted(
                (lab, n, self.copies_remaining[lab][n])
                for lab in self.copies_remaining
                for n in self.copies_remaining[lab]
            )
        )
        inflight_copies = tuple(
            sorted((lab, tuple(sorted(ns))) for lab, ns in self.copies_inflight.items() if ns)
        )
        delivered_key = tuple(sorted(self.copies_delivered))
        running_key = tuple(sorted(self.running.items()))
        return (
            busy_key,
            tuple(sorted(self.completed)),
            weights_key,
            copies_key,
            inflight_copies,
            delivered_key,
            running_key,
            self.link_busy_until,
        )

    def _snapshot(self) -> dict:
        return {
            "segments": [s.__dict__.copy() for s in self.segments],
            "transfers": [t.__dict__.copy() for t in self.transfers],
        }

    def _pack(self, snapshot: dict) -> dict:
        return {
            "feasible": True,
            "makespan": max((s["finish"] for s in snapshot["segments"]), default=0),
            "segments": [Segment(**s) for s in snapshot["segments"]],
            "transfers": [Transfer(**t) for t in snapshot["transfers"]],
            "nodes_explored": self.nodes_explored,
        }

    # ------------------------------------------------------------------ #
    # Deterministic greedy control solver
    # ------------------------------------------------------------------ #
    def greedy(self) -> Optional[dict]:
        """Legal baseline: always move the most-reused pending tensor first.

        Transfer priority is the number of activities needing the payload
        (descending): a reusable public tensor therefore wins over a tensor
        feeding only the critical-path step.  Compute greedily starts every
        startable activity.  ``None`` means the policy cannot fit the horizon.
        """
        self.reset()
        self.nodes_explored = 0
        while len(self.completed) < len(self.step_by_id):
            nxt = self.next_event()
            if nxt is not None:
                if nxt > self.p.horizon:
                    return None
                self.advance(nxt)
                if len(self.completed) == len(self.step_by_id):
                    break
            start = self.t
            if start >= self.p.horizon:
                return None
            started_any = False
            for act in sorted(self._startable_activities(start), key=lambda a: a.activity_id):
                if self.can_start(act, start):
                    self.start_activity(act, start)
                    started_any = True
            link_free = self.inflight_transfer is None and start >= self.link_busy_until
            if link_free:
                candidates = self.transfer_candidates(start)
                if candidates:
                    def score(cand: Tuple[str, str, int]) -> Tuple[int, str, int]:
                        lab, kind, _target = cand
                        if kind == "weight":
                            need = len(self.weight_needers.get(lab, ()))
                        else:
                            need = len(self.tensor_needers.get(lab, ()))
                        return (-need, lab, cand[2])

                    candidates.sort(key=score)
                    lab, kind, target = candidates[0]
                    if start + self.p.link_time > self.p.horizon:
                        return None
                    self.start_transfer(lab, kind, target, start)
                    started_any = True
            if not started_any and self.next_event() is None:
                return None  # deadlock: prerequisites can never arrive
        return self._pack(self._snapshot())
