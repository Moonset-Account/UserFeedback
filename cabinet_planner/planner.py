"""Shortest safe re-wiring sequence for a room of dual-supply appliances.

Model
=====

Each appliance is dual-supply: it has two power *ends*, a ``main`` end and a
``standby`` end, each plugged into one socket.  The main end conducts; if its
feeder trips, the change-over switch hands the load to the standby end, whose
socket is on a different feeder.  A socket belongs to one feeder and one phase.

A *step* relocates exactly one power end of one appliance into a different
socket from that appliance's ``allowed`` list.  The other end stays put.  Only
one end moves per slot and slots are one apart ("动作间隔一个时隙").

Load and surge
--------------

An appliance's whole power lands on the phase of its *conducting* socket.

* Normally that is the main end's socket, and the appliance draws ``run``.
* When the conducting path changes - the main end moves, or a feeder fault
  forces the load onto the standby end - the appliance draws ``surge`` on that
  slot (``当拍``) and ``run`` from the next slot on (``下一拍``).
* Moving the *standby* end changes nothing that conducts, so it draws ``run``;
  it is a preparation step.

Safety, checked at every slot
-----------------------------

Let ``L(p; F)`` be the summed power on phase ``p`` of feeder ``F``.  A slot is
safe when:

1. **interleaving** - each appliance's two ends sit on different feeders, so a
   single feeder fault can never take both ends;
2. **nominal** - ``L(p; F) <= limit(F, p)`` everywhere;
3. **every single-feeder fault** - for every feeder ``G``, the appliances
   conducting from ``G`` hand over to their standby ends.  The resulting load
   must fit every limit both ``当拍`` (the hand-over, at surge) and ``下一拍``
   (the settled hand-over, at run).

The planner checks 2 and 3 on the start wiring, on every successor wiring, and
on the settled target.  A breadth-first search over wirings whose every slot
is safe returns the shortest safe sequence; the first time the target wiring
is reached it is therefore optimal in number of moves.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterator, Mapping, Sequence

from .loads import ZERO, format_quantity
from .model import Scenario

#: A wiring is ``((appliance, main_socket, standby_socket), ...)`` in scenario
#: order.  It is hashable and directly usable as a BFS key.
Wiring = tuple[tuple[str, str, str], ...]


# ---------------------------------------------------------------------------
# wiring helpers
# ---------------------------------------------------------------------------


def wiring_as_mapping(
    scenario: Scenario, wiring: Wiring
) -> dict[str, tuple[str, str]]:
    """``appliance -> (main_socket, standby_socket)``."""
    del scenario
    return {name: (main, standby) for name, main, standby in wiring}


def wiring_as_dicts(scenario: Scenario, wiring: Wiring) -> dict[str, dict[str, str]]:
    """Readable form: ``appliance -> {"main": socket, "standby": socket}``."""
    del scenario
    return {
        name: {"main": main, "standby": standby}
        for name, main, standby in wiring
    }


def make_wiring(
    scenario: Scenario, assignment: Mapping[str, tuple[str, str]]
) -> Wiring:
    """Build a canonical wiring from ``name -> (main, standby)``."""
    return tuple((app.name, *assignment[app.name]) for app in scenario.appliances)


def start_wiring(scenario: Scenario) -> Wiring:
    return tuple(
        (app.name, app.start.main, app.start.standby) for app in scenario.appliances
    )


def target_wiring(scenario: Scenario) -> Wiring:
    return tuple(
        (app.name, app.target.main, app.target.standby) for app in scenario.appliances
    )


# ---------------------------------------------------------------------------
# load computation
# ---------------------------------------------------------------------------

LoadMap = dict[tuple[str, int], Fraction]


def _phase_keys(scenario: Scenario) -> tuple[tuple[str, int], ...]:
    """The (feeder, phase) pairs that physically exist, in a stable order."""
    return tuple(
        (feeder, phase)
        for feeder in scenario.feeders
        for phase in sorted(scenario.phases_on(feeder))
    )


def _empty_load(scenario: Scenario, keys: tuple[tuple[str, int], ...] | None = None) -> LoadMap:
    if keys is None:
        keys = _phase_keys(scenario)
    return {key: ZERO for key in keys}


def _put(load: LoadMap, scenario: Scenario, socket: str, power: Fraction) -> None:
    sock = scenario.sockets[socket]
    load[(sock.feeder, sock.phase)] += power


@dataclass(frozen=True)
class FaultLoad:
    """Load on the slot a feeder trips (``now``) and the following slot (``next``)."""

    feeder: str
    now: Mapping[tuple[str, int], Fraction]
    next: Mapping[tuple[str, int], Fraction]


@dataclass(frozen=True)
class SlotLoad:
    """Load of one wiring at one slot, nominal and under every feeder fault."""

    slot: int
    #: appliance whose conducting path changed this slot (drawing surge), or None.
    surging: str | None
    nominal: Mapping[tuple[str, int], Fraction]
    faults: Mapping[str, FaultLoad]


def _nominal_load(
    scenario: Scenario, main_of: Mapping[str, str], surging: str | None
) -> LoadMap:
    load = _empty_load(scenario)
    for app in scenario.appliances:
        power = app.surge if app.name == surging else app.run
        _put(load, scenario, main_of[app.name], power)
    return load


def _fault_load(
    scenario: Scenario,
    main_of: Mapping[str, str],
    standby_of: Mapping[str, str],
    faulted: str,
    *,
    surging: str | None,
    take_over_surge: bool,
) -> LoadMap:
    """Load when *faulted* trips.

    Appliances conducting from *faulted* hand over to standby: they draw
    ``surge`` when ``take_over_surge`` (the ``当拍`` hand-over) and ``run``
    otherwise (the ``下一拍`` steady hand-over).  All other appliances draw
    their slot power - ``surge`` only for the appliance that moved its main end
    this slot.
    """
    load = _empty_load(scenario)
    for app in scenario.appliances:
        on_faulted = scenario.sockets[main_of[app.name]].feeder == faulted
        if on_faulted:
            socket = standby_of[app.name]
            power = app.surge if take_over_surge else app.run
        else:
            socket = main_of[app.name]
            power = app.surge if app.name == surging else app.run
        _put(load, scenario, socket, power)
    return load


def slot_load(
    scenario: Scenario,
    wiring: Wiring,
    surging: str | None = None,
    slot: int = 0,
) -> SlotLoad:
    """Compute nominal and every-fault load of one wiring at one slot.

    ``surging`` names the appliance whose conducting path changed this slot
    (it draws its surge); ``None`` means every appliance runs at steady power.
    """
    main_of = {name: main for name, main, _ in wiring}
    standby_of = {name: standby for name, _, standby in wiring}
    nominal = _nominal_load(scenario, main_of, surging)
    faults: dict[str, FaultLoad] = {}
    for faulted in scenario.feeders:
        faults[faulted] = FaultLoad(
            feeder=faulted,
            now=_fault_load(
                scenario,
                main_of,
                standby_of,
                faulted,
                surging=surging,
                take_over_surge=True,
            ),
            next=_fault_load(
                scenario,
                main_of,
                standby_of,
                faulted,
                surging=None,
                take_over_surge=False,
            ),
        )
    return SlotLoad(slot=slot, surging=surging, nominal=nominal, faults=faults)


# ---------------------------------------------------------------------------
# safety checks
# ---------------------------------------------------------------------------


def structural_violations(scenario: Scenario, wiring: Wiring) -> tuple[str, ...]:
    """Problems that make a wiring unusable regardless of load."""
    violations: list[str] = []
    occupied: dict[str, str] = {}
    for name, main, standby in wiring:
        if main == standby:
            violations.append(f"{name}: main and standby are the same socket {main!r}")
        elif scenario.sockets[main].feeder == scenario.sockets[standby].feeder:
            violations.append(
                f"{name}: both ends on feeder {scenario.sockets[main].feeder!r}, "
                f"one feeder fault would darken it"
            )
        for end, sock in (("main", main), ("standby", standby)):
            if sock in occupied:
                violations.append(
                    f"socket {sock!r} holds both {occupied[sock]} and {name}/{end}"
                )
            else:
                occupied[sock] = f"{name}/{end}"
    return tuple(violations)


def _limit_violations(
    scenario: Scenario, load: Mapping[tuple[str, int], Fraction], label: str
) -> list[str]:
    out: list[str] = []
    for (feeder, phase), value in sorted(load.items()):
        limit = scenario.limit(feeder, phase)
        if value > limit:
            out.append(
                f"{label}: load {format_quantity(value)} > limit "
                f"{format_quantity(limit)} on feeder {feeder!r} phase {phase}"
            )
    return out


def load_violations(scenario: Scenario, slot: SlotLoad) -> tuple[str, ...]:
    """Capacity violations of a computed slot: nominal and every fault beat."""
    violations = _limit_violations(scenario, slot.nominal, f"slot {slot.slot} nominal")
    for faulted, fault in sorted(slot.faults.items()):
        violations += _limit_violations(
            scenario, fault.now, f"slot {slot.slot} fault {faulted!r} 当拍"
        )
        violations += _limit_violations(
            scenario, fault.next, f"slot {slot.slot} fault {faulted!r} 下一拍"
        )
    return tuple(violations)


def check_slot(
    scenario: Scenario,
    wiring: Wiring,
    surging: str | None = None,
    slot: int = 0,
) -> tuple[SlotLoad, tuple[str, ...]]:
    """Full check of one wiring at one slot; returns the slot and violations."""
    structural = structural_violations(scenario, wiring)
    computed = slot_load(scenario, wiring, surging, slot=slot)
    return computed, structural + load_violations(scenario, computed)


# ---------------------------------------------------------------------------
# headroom
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Headroom:
    """Tightest (feeder, phase) of one slot across nominal and every fault beat."""

    spare: Fraction
    feeder: str
    phase: int
    situation: str  # "nominal", "fault:<F>:now" or "fault:<F>:next"
    slot: int

    def describe(self) -> str:
        return (
            f"slot {self.slot}, phase {self.phase} on feeder {self.feeder!r} "
            f"under {self.situation}: spare {format_quantity(self.spare)}"
        )


def slot_headroom(scenario: Scenario, slot: SlotLoad) -> Headroom:
    """Minimum spare of *slot*; ties break by situation, feeder, phase."""
    rows: list[tuple[Fraction, str, str, int]] = []
    for (feeder, phase), value in slot.nominal.items():
        rows.append((scenario.limit(feeder, phase) - value, "nominal", feeder, phase))
    for faulted, fault in slot.faults.items():
        for label, load in (
            (f"fault:{faulted}:now", fault.now),
            (f"fault:{faulted}:next", fault.next),
        ):
            for (feeder, phase), value in load.items():
                rows.append(
                    (scenario.limit(feeder, phase) - value, label, feeder, phase)
                )
    if not rows:
        raise ValueError("scenario has no feeder/phase pair to measure")
    spare, situation, feeder, phase = min(rows)
    return Headroom(
        spare=spare, feeder=feeder, phase=phase, situation=situation, slot=slot.slot
    )


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """One power end moved from one socket to another."""

    slot: int
    appliance: str
    end: str  # "main" or "standby"
    source: str
    destination: str
    #: whether this move changed the conducting path (and thus drew surge)
    switched: bool

    def describe(self) -> str:
        surge = " (switchover, surge)" if self.switched else " (standby prep, run)"
        return (
            f"slot {self.slot}: move {self.appliance} {self.end} end "
            f"{self.source!r} -> {self.destination!r}{surge}"
        )


class SearchStatus:
    OK = "ok"
    START_UNSAFE = "start_unsafe"
    TARGET_UNSAFE = "target_unsafe"
    BOTH_UNSAFE = "both_unsafe"
    UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class PlanResult:
    """Outcome of planning one scenario."""

    status: str
    scenario: Scenario
    moves: tuple[Move, ...] = ()
    slots: tuple[SlotLoad, ...] = ()
    explored: int = 0
    diagnosis: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status == SearchStatus.OK

    def headrooms(self) -> tuple[Headroom, ...]:
        return tuple(slot_headroom(self.scenario, slot) for slot in self.slots)

    def tightest(self) -> Headroom | None:
        heads = self.headrooms()
        if not heads:
            return None
        return min(
            heads, key=lambda h: (h.spare, h.slot, h.situation, h.feeder, h.phase)
        )


def _successors(
    scenario: Scenario,
    wiring: Wiring,
    safe_cache: dict[tuple[Wiring, str | None], bool] | None = None,
) -> Iterator[tuple[Move, Wiring]]:
    """Every one-end move from *wiring* that yields a sound, capacity-safe slot.

    The returned :class:`Move` has slot ``-1``; the caller stamps it.  A move
    to the other end's socket, to an occupied socket, or to the same feeder as
    the other end is skipped; the resulting slot must pass the full nominal
    and every-fault check.  ``safe_cache`` memoises those checks, which are the
    search's hot spot.
    """
    by_name = {app.name: app for app in scenario.appliances}
    occupied = {sock for _, main, standby in wiring for sock in (main, standby)}
    for name, main, standby in wiring:
        app = by_name[name]
        for end, current, other in (("main", main, standby), ("standby", standby, main)):
            for dest in app.allowed:
                if dest == current or dest == other or dest in occupied:
                    continue
                new_main, new_standby = (
                    (dest, standby) if end == "main" else (main, dest)
                )
                if scenario.sockets[new_main].feeder == scenario.sockets[new_standby].feeder:
                    continue
                new_wiring = tuple(
                    (n, new_main, new_standby) if n == name else (n, mn, st)
                    for n, mn, st in wiring
                )
                switched = end == "main"
                surging = name if switched else None
                key = (new_wiring, surging)
                if safe_cache is not None and key in safe_cache:
                    safe = safe_cache[key]
                else:
                    _, problems = check_slot(scenario, new_wiring, surging=surging, slot=-1)
                    safe = not problems
                    if safe_cache is not None:
                        safe_cache[key] = safe
                if not safe:
                    continue
                yield (
                    Move(
                        slot=-1,
                        appliance=name,
                        end=end,
                        source=current,
                        destination=dest,
                        switched=switched,
                    ),
                    new_wiring,
                )


def _replay(
    scenario: Scenario, start: Wiring, moves: Sequence[Move]
) -> list[SlotLoad]:
    """Rebuild every slot: slot 0 start, each move's slot, and the settling slot.

    Slot 0 is the start wiring at run power.  Move *k* (1-based) produces the
    wiring of slot *k*; the appliance surging there is the one whose main end
    moved.  Slot ``len(moves) + 1`` is the settled target at run power.
    """
    mapping = wiring_as_mapping(scenario, start)
    slots: list[SlotLoad] = [slot_load(scenario, start, None, slot=0)]
    for move in moves:
        main, standby = mapping[move.appliance]
        mapping[move.appliance] = (
            (move.destination, standby)
            if move.end == "main"
            else (main, move.destination)
        )
        wiring = make_wiring(scenario, mapping)
        surging = move.appliance if move.switched else None
        slots.append(slot_load(scenario, wiring, surging, slot=move.slot))
    settled = make_wiring(scenario, mapping)
    slots.append(slot_load(scenario, settled, None, slot=len(moves) + 1))
    return slots


def _heuristic(scenario: Scenario, target: Wiring) -> "callable":
    """Admissible estimate: ends still away from their target socket.

    One move relocates a single end, so it can fix at most one end; the number
    of misplaced ends is a lower bound on the remaining moves.  It never
    overestimates, so A* stays optimal.
    """
    goal = {name: (main, standby) for name, main, standby in target}

    def estimate(wiring: Wiring) -> int:
        count = 0
        for name, main, standby in wiring:
            goal_main, goal_standby = goal[name]
            if main != goal_main:
                count += 1
            if standby != goal_standby:
                count += 1
        return count

    return estimate


def plan(scenario: Scenario) -> PlanResult:
    """Find a shortest safe sequence from the start wiring to the target.

    Endpoint diagnosis is independent of reachability: the start and the
    target wirings are each checked on their own.  Only when both are safe is
    the search run, and only when it exhausts every reachable safe wiring is
    the outcome ``UNREACHABLE`` (i.e. the obstacle is strictly in the middle).
    """

    start = start_wiring(scenario)
    target = target_wiring(scenario)

    start_slot, start_problems = check_slot(scenario, start, surging=None, slot=0)
    if start == target:
        # Only one wiring is involved; a problem with it is a start problem.
        if start_problems:
            return PlanResult(
                status=SearchStatus.START_UNSAFE,
                scenario=scenario,
                slots=(start_slot,),
                diagnosis=tuple(f"start: {item}" for item in start_problems),
            )
        return PlanResult(
            status=SearchStatus.OK,
            scenario=scenario,
            moves=(),
            slots=(start_slot,),
            explored=1,
        )

    target_slot, target_problems = check_slot(scenario, target, surging=None, slot=0)

    if start_problems:
        status = (
            SearchStatus.BOTH_UNSAFE if target_problems else SearchStatus.START_UNSAFE
        )
        diagnosis = tuple(f"start: {item}" for item in start_problems)
        if target_problems:
            diagnosis += tuple(f"target: {item}" for item in target_problems)
        return PlanResult(
            status=status,
            scenario=scenario,
            slots=(start_slot, target_slot) if target_problems else (start_slot,),
            diagnosis=diagnosis,
        )

    if target_problems:
        return PlanResult(
            status=SearchStatus.TARGET_UNSAFE,
            scenario=scenario,
            slots=(start_slot, target_slot),
            diagnosis=tuple(f"target: {item}" for item in target_problems),
        )

    heuristic = _heuristic(scenario, target)
    parent: dict[Wiring, tuple[Wiring, Move] | None] = {start: None}
    depth: dict[Wiring, int] = {start: 0}
    frontier: list[tuple[int, int, Wiring]] = [(heuristic(start), 0, start)]
    counter = 0
    explored = 0
    safe_cache: dict[tuple[Wiring, str | None], bool] = {}

    while frontier:
        _, _, current = heapq.heappop(frontier)
        explored += 1
        if current == target:
            moves: list[Move] = []
            cursor: Wiring | None = current
            while cursor is not None and parent[cursor] is not None:
                prev, stamped_move = parent[cursor]
                moves.append(stamped_move)
                cursor = prev
            moves.reverse()
            return PlanResult(
                status=SearchStatus.OK,
                scenario=scenario,
                moves=tuple(moves),
                slots=tuple(_replay(scenario, start, moves)),
                explored=explored,
            )
        for move, nxt in _successors(scenario, current, safe_cache):
            slot_index = depth[current] + 1
            if nxt in depth and depth[nxt] <= slot_index:
                continue
            stamped = Move(
                slot=slot_index,
                appliance=move.appliance,
                end=move.end,
                source=move.source,
                destination=move.destination,
                switched=move.switched,
            )
            parent[nxt] = (current, stamped)
            depth[nxt] = slot_index
            counter += 1
            heapq.heappush(frontier, (slot_index + heuristic(nxt), counter, nxt))

    return PlanResult(
        status=SearchStatus.UNREACHABLE,
        scenario=scenario,
        explored=explored,
        diagnosis=(
            f"start and target wirings are each safe, but all {explored} reachable "
            f"safe wirings were exhausted without producing the target",
        ),
    )


__all__ = [
    "FaultLoad",
    "Headroom",
    "Move",
    "PlanResult",
    "SearchStatus",
    "SlotLoad",
    "check_slot",
    "load_violations",
    "make_wiring",
    "plan",
    "slot_headroom",
    "slot_load",
    "start_wiring",
    "structural_violations",
    "target_wiring",
    "wiring_as_dicts",
    "wiring_as_mapping",
]
