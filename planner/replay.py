"""Independent trajectory replay and legality verification.

The replay rebuilds every occupancy timeline from scratch using only the
public :class:`~planner.model.Problem` description and the committed
segments/transfers.  It never trusts the search engine's internal counters,
so a green replay is real evidence that the trajectory is legal:

* at most :data:`~planner.model.SLOTS_PER_NODE` activities per node/slot,
* the single link carries at most one transfer per slot,
* every dependency tensor is produced and resident at the reader before the
  consumer starts, and is retained until that reader's last consumer ends,
* every required weight variant is resident when an activity starts,
* fusion groups run as one contiguous activity and internal edges are not
  transferred,
* per-node memory never exceeds its cap at any integer slot,
* every interval lies inside the horizon.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from .engine import Segment, Transfer, TENSOR_PREFIX, tensor_label, weight_label
from .model import NODES, Problem, SLOTS_PER_NODE


@dataclass
class SlotUsage:
    """Occupancy of one compute slot over the horizon."""

    node: int
    slot: int
    segments: List[Segment] = field(default_factory=list)


@dataclass
class LinkUsage:
    """Timeline of the single bidirectional link."""

    transfers: List[Transfer]


@dataclass
class NodeMemory:
    """Per-slot memory level and the contributing intervals."""

    node: int
    cap: int
    level: List[int]
    peak: int
    peak_slot: int
    weight_intervals: List[Tuple[str, int, int, int]]
    tensor_intervals: List[Tuple[str, int, int, int]]
    workspace_intervals: List[Tuple[str, int, int, int]]


@dataclass
class Replay:
    feasible: bool
    makespan: int
    slot_usage: List[SlotUsage]
    link_usage: LinkUsage
    node_memory: List[NodeMemory]
    violations: List[str]

    def assert_valid(self) -> None:
        if not self.feasible:
            raise AssertionError("illegal trajectory:\n  - " + "\n  - ".join(self.violations))


def replay(problem: Problem, segments: List[Segment], transfers: List[Transfer]) -> Replay:
    p = problem
    H = p.horizon
    violations: List[str] = []
    step_by_id = {s.step_id: s for s in p.steps}
    weight_by_label = {
        weight_label(w.name, w.version, w.precision): w for w in p.weights
    }

    # ---- horizon / basic interval checks --------------------------------
    for seg in segments:
        if not (0 <= seg.start < seg.finish <= H):
            violations.append(f"segment {seg.activity_id} outside horizon: {seg.start}..{seg.finish}")
    for tr in transfers:
        if not (0 <= tr.start < tr.finish <= H):
            violations.append(f"transfer {tr.label} outside horizon: {tr.start}..{tr.finish}")
        if tr.source == tr.target or tr.source not in (0, 1) or tr.target not in (0, 1):
            violations.append(f"transfer {tr.label} has illegal endpoints {tr.source}->{tr.target}")

    # ---- slot exclusivity ------------------------------------------------
    slot_usage = [
        SlotUsage(node=n, slot=s) for n in range(NODES) for s in range(SLOTS_PER_NODE)
    ]
    for seg in sorted(segments, key=lambda s: (s.node, s.slot, s.start)):
        if seg.slot not in range(SLOTS_PER_NODE):
            violations.append(f"segment {seg.activity_id} uses illegal slot {seg.slot}")
            continue
        usage = slot_usage[seg.node * SLOTS_PER_NODE + seg.slot]
        if usage.segments and seg.start < usage.segments[-1].finish:
            violations.append(
                f"slot overlap on node {seg.node} slot {seg.slot}: "
                f"{usage.segments[-1].activity_id} vs {seg.activity_id}"
            )
        usage.segments.append(seg)

    # ---- every step covered exactly once ---------------------------------
    covered: List[str] = []
    for seg in segments:
        covered.extend(seg.members)
    if sorted(covered) != sorted(step_by_id):
        violations.append(f"step coverage mismatch: covered={sorted(covered)}")

    # ---- fusion contiguity and internal-edge rule ------------------------
    fusion_members = {m: f for f in p.fusions for m in f.members}
    for f in p.fusions:
        own = [seg for seg in segments if set(seg.members) == set(f.members)]
        if len(own) != 1:
            violations.append(f"fusion {f.members} not executed as exactly one activity")
            continue
        seg = own[0]
        expected_duration = sum(step_by_id[m].duration for m in f.members)
        if seg.finish - seg.start != expected_duration:
            violations.append(f"fusion {f.members} duration mismatch")
        expected_ws = f.workspace + sum(step_by_id[m].workspace for m in f.members)
        if seg.workspace != expected_ws:
            violations.append(f"fusion {f.members} workspace {seg.workspace} != {expected_ws}")
    internal_edges = set()
    for f in p.fusions:
        members = set(f.members)
        for m in f.members:
            for d in step_by_id[m].deps:
                if d in members:
                    internal_edges.add((d, m))

    # ---- link serialization ----------------------------------------------
    for a, b in zip(sorted(transfers, key=lambda t: t.start), sorted(transfers, key=lambda t: t.start)[1:]):
        if b.start < a.finish:
            violations.append(f"link overlap: {a.label} ({a.start}..{a.finish}) vs {b.label} ({b.start}..{b.finish})")
    link_usage = LinkUsage(transfers=sorted(transfers, key=lambda t: t.start))

    # ---- weight residency when activities start --------------------------
    weight_arrival: Dict[str, Dict[int, int]] = {lab: {w.home_node: 0} for lab, w in weight_by_label.items()}
    for tr in transfers:
        if tr.kind != "weight":
            continue
        if tr.label not in weight_by_label:
            violations.append(f"unknown weight transferred: {tr.label}")
            continue
        w = weight_by_label[tr.label]
        if tr.source not in weight_arrival[tr.label]:
            violations.append(f"weight {tr.label} sent from node {tr.source} that never held it")
        else:
            arr = weight_arrival[tr.label].get(tr.target)
            if arr is not None:
                violations.append(f"weight {tr.label} re-transferred to node {tr.target} already holding it")
            else:
                weight_arrival[tr.label][tr.target] = tr.finish
        if tr.size != w.size:
            violations.append(f"weight {tr.label} transferred size {tr.size} != declared {w.size}")

    for seg in segments:
        for lab in seg.weight_labels:
            if lab not in weight_arrival:
                violations.append(f"activity {seg.activity_id} needs unknown weight {lab}")
            elif weight_arrival[lab].get(seg.node, H + 1) > seg.start:
                violations.append(
                    f"activity {seg.activity_id} starts at {seg.start} before weight {lab} "
                    f"arrives on node {seg.node}"
                )

    # ---- activation production / retention -------------------------------
    seg_of_step: Dict[str, Segment] = {}
    for seg in segments:
        for m in seg.members:
            seg_of_step[m] = seg
    tensor_consumers: Dict[str, Dict[int, List[str]]] = {
        tensor_label(s.step_id): {0: [], 1: []} for s in p.steps
    }
    for s in p.steps:
        for d in s.deps:
            tensor_consumers[tensor_label(d)][s.node].append(s.step_id)

    # Record copy intervals per (label, node): [arrival, release).
    copy_arrival: Dict[Tuple[str, int], int] = {}
    for s in p.steps:
        lab = tensor_label(s.step_id)
        producer_node = step_by_id[s.step_id].node
        if tensor_consumers[lab][producer_node]:
            copy_arrival[(lab, producer_node)] = seg_of_step[s.step_id].finish
    for tr in transfers:
        if tr.kind != "tensor":
            continue
        if not tr.label.startswith(TENSOR_PREFIX):
            violations.append(f"illegal tensor transfer label {tr.label}")
            continue
        producer = tr.label[len(TENSOR_PREFIX):]
        if producer not in step_by_id:
            violations.append(f"transfer of unknown tensor {tr.label}")
            continue
        src = step_by_id[producer].node
        if tr.source != src:
            violations.append(f"tensor {tr.label} sent from {tr.source}, producer lives on {src}")
        if tr.size != step_by_id[producer].output_size:
            violations.append(f"tensor {tr.label} size mismatch")
        key = (tr.label, tr.target)
        if key in copy_arrival:
            violations.append(f"tensor {tr.label} duplicated onto node {tr.target}")
        copy_arrival[key] = tr.finish
        if seg_of_step[producer].finish > tr.start:
            violations.append(f"tensor {tr.label} transferred before producer finished")

    # Dependency ordering + read-side retention.
    release_at: Dict[Tuple[str, int], int] = {}
    for s in p.steps:
        for d in s.deps:
            if (d, s.step_id) in internal_edges:
                # Internal fusion edge: must run inside one contiguous segment.
                if seg_of_step[d] is not seg_of_step[s.step_id]:
                    violations.append(f"internal fusion edge {d}->{s.step_id} split across activities")
                continue
            lab = tensor_label(d)
            n = s.node
            key = (lab, n)
            if key not in copy_arrival:
                violations.append(f"step {s.step_id} on node {n} never receives tensor {lab}")
                continue
            if copy_arrival[key] > seg_of_step[s.step_id].start:
                violations.append(
                    f"step {s.step_id} starts at {seg_of_step[s.step_id].start} "
                    f"but tensor {lab} only arrives at {copy_arrival[key]}"
                )
            release_at[key] = max(release_at.get(key, 0), seg_of_step[s.step_id].finish)

    # ---- memory timelines ------------------------------------------------
    node_memory: List[NodeMemory] = []
    for n in range(NODES):
        deltas = [0] * (H + 2)
        weight_intervals: List[Tuple[str, int, int, int]] = []
        tensor_intervals: List[Tuple[str, int, int, int]] = []
        workspace_intervals: List[Tuple[str, int, int, int]] = []

        def add(start: int, finish: int, size: int) -> None:
            if size == 0 or finish <= start:
                return
            deltas[start] += size
            deltas[finish] -= size

        for lab, arrivals in weight_arrival.items():
            if n in arrivals:
                w = weight_by_label[lab]
                add(arrivals[n], H + 1, w.size)
                weight_intervals.append((lab, arrivals[n], H + 1, w.size))

        for (lab, node), arrival in copy_arrival.items():
            if node != n:
                continue
            size = step_by_id[lab[len(TENSOR_PREFIX):]].output_size
            release = release_at.get((lab, n), arrival)
            if release < arrival:
                release = arrival
            add(arrival, release, size)
            tensor_intervals.append((lab, arrival, release, size))

        for seg in segments:
            if seg.node != n:
                continue
            add(seg.start, seg.finish, seg.workspace)
            workspace_intervals.append(
                (seg.activity_id, seg.start, seg.finish, seg.workspace)
            )

        level: List[int] = []
        cur = 0
        peak = 0
        peak_slot = 0
        for t in range(H + 1):
            cur += deltas[t]
            level.append(cur)
            if cur > peak:
                peak = cur
                peak_slot = t
        if peak > p.node_memory[n]:
            violations.append(
                f"node {n} memory peak {peak} at slot {peak_slot} exceeds cap {p.node_memory[n]}"
            )
        node_memory.append(
            NodeMemory(
                node=n,
                cap=p.node_memory[n],
                level=level,
                peak=peak,
                peak_slot=peak_slot,
                weight_intervals=weight_intervals,
                tensor_intervals=tensor_intervals,
                workspace_intervals=workspace_intervals,
            )
        )

    makespan = max((seg.finish for seg in segments), default=0)
    return Replay(
        feasible=not violations,
        makespan=makespan,
        slot_usage=slot_usage,
        link_usage=link_usage,
        node_memory=node_memory,
        violations=violations,
    )
