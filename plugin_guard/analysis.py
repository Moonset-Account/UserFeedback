"""Pre-load ownership verification, independent of the explanation history.

Model
-----
A program has a fixed set of slots (``slot_count``).  Each slot is either

* free,
* holding an *owned* handle (``acquire`` writes one, ``move`` relocates it,
  ``destroy`` clears it), or
* holding a *borrowed alias* of an owned handle (``borrow`` writes one,
  ``end_borrow`` clears it).

An handle therefore has at most one owning slot (acquiring an already-owned
handle is refused), while any number of borrow aliases may exist, each in its
own slot.  Since handles are drawn from the finite set named by the
instructions and there is a fixed number of slots, the state space is finite.

Rule precedence
---------------
Each instruction may violate more than one rule at once; the reported rule is
the first in this order:

* ``acquire``: handle-already-owned, then target-slot-occupied.
* ``move``:    source-handle-not-owned, then move-while-borrowed, then
               target-slot-occupied.
* ``borrow``:  handle-not-owned, then target-slot-occupied.
* ``end_borrow``: no-live-borrow-for-(handle, slot).
* ``destroy``: handle-not-owned, then destroy-while-borrowed.
* ``exit``:    any slot still occupied (owned handle or live borrow).

Branch guards are ignored: both successors are always explored, so a
condition is never assumed to take a particular value.

Search
------
Breadth-first exploration over ``(instruction, state)`` pairs.  Every
transition is deterministic, so visiting a pair once explores all of its
behaviour; repeated pairs are not expanded, which is what makes loops that
acquire/release normally converge (they return to a state pair already seen).
Because BFS levels are shortest-path lengths, the first level carrying a
violation gives the shortest failing instruction path; ties break on the
lexicographically smallest id sequence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple, Union

from .model import EXIT_OP, Instruction, Program, parse_program

# --- rule identifiers ------------------------------------------------------

R_ACQUIRE_ALREADY_OWNED = "acquire-handle-already-owned"
R_ACQUIRE_SLOT_OCCUPIED = "acquire-target-slot-occupied"
R_MOVE_NOT_OWNED = "move-source-handle-not-owned"
R_MOVE_WHILE_BORROWED = "move-forbidden-while-borrowed"
R_MOVE_SLOT_OCCUPIED = "move-target-slot-occupied"
R_BORROW_NOT_OWNED = "borrow-requires-owned-handle"
R_BORROW_SLOT_OCCUPIED = "borrow-target-slot-occupied"
R_END_BORROW_NO_LIVE = "end-borrow-requires-live-borrow"
R_DESTROY_NOT_OWNED = "destroy-requires-owned-handle"
R_DESTROY_WHILE_BORROWED = "destroy-forbidden-while-borrowed"
R_EXIT_UNSETTLED = "exit-requires-all-borrows-and-ownership-settled"

RULE_MESSAGES = {
    R_ACQUIRE_ALREADY_OWNED: "handle already has an owner; a handle may have "
    "only one owner at a time",
    R_ACQUIRE_SLOT_OCCUPIED: "acquire target slot is already occupied",
    R_MOVE_NOT_OWNED: "move source does not own the handle",
    R_MOVE_WHILE_BORROWED: "handle has a live borrow and cannot move",
    R_MOVE_SLOT_OCCUPIED: "move target slot is already occupied",
    R_BORROW_NOT_OWNED: "borrow requires a handle owned by this program",
    R_BORROW_SLOT_OCCUPIED: "borrow target slot is already occupied",
    R_END_BORROW_NO_LIVE: "end_borrow has no live borrow of this handle "
    "in this slot",
    R_DESTROY_NOT_OWNED: "destroy requires an owned handle",
    R_DESTROY_WHILE_BORROWED: "handle has a live borrow and cannot be destroyed",
    R_EXIT_UNSETTLED: "exit reached while slots still hold owned handles or "
    "live borrows",
}

# Slot values: None = free; ("own", handle); ("borrow", handle)
SlotValue = Union[None, Tuple[str, int]]

# Safety valve: fail closed instead of accepting when exploration explodes.
DEFAULT_MAX_STATES = 500_000


class AnalysisLimitError(RuntimeError):
    """The state space exceeded the configured budget; nothing may be accepted."""


# --- state -----------------------------------------------------------------


@dataclass(frozen=True)
class State:
    slots: tuple[SlotValue, ...]

    @classmethod
    def initial(cls, slot_count: int) -> "State":
        return cls((None,) * slot_count)

    def owned_slot(self, handle: int) -> Optional[int]:
        for index, value in enumerate(self.slots):
            if value is not None and value[0] == "own" and value[1] == handle:
                return index
        return None

    def has_alias(self, handle: int) -> bool:
        return any(
            value is not None and value[0] == "borrow" and value[1] == handle
            for value in self.slots
        )

    def occupied(self, slot: int) -> bool:
        return self.slots[slot] is not None

    def settled(self) -> bool:
        return all(value is None for value in self.slots)

    def with_slot(self, slot: int, value: SlotValue) -> "State":
        slots = list(self.slots)
        slots[slot] = value
        return State(tuple(slots))


# --- results ---------------------------------------------------------------


@dataclass(frozen=True)
class Violation:
    rule: str
    instruction: int
    message: str = field(init=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "message", RULE_MESSAGES[self.rule])

    def describe(self) -> str:
        return f"instruction {self.instruction}: {self.rule} ({self.message})"


@dataclass(frozen=True)
class Acceptance:
    """Program accepted: every reachable path conforms."""

    reachable_instructions: frozenset[int]

    def describe(self) -> str:
        count = len(self.reachable_instructions)
        return (
            "accepted: every reachable path conforms "
            f"({count} reachable instruction(s))"
        )


@dataclass(frozen=True)
class Rejection:
    """Rejected: shortest failing instruction path + the first broken rule."""

    path: tuple[int, ...]
    rule: str
    violation: Violation

    def describe(self) -> str:
        chain = " -> ".join(str(i) for i in self.path)
        return f"rejected at path [{chain}]: {self.rule} ({self.violation.message})"


Verdict = Union[Acceptance, Rejection]


# --- transfer function ------------------------------------------------------


def _transition(instr: Instruction, state: State) -> tuple[str | None, State | None]:
    """Return ``(rule, next_state)``.  ``rule`` is ``None`` when allowed; a
    clean ``exit`` yields ``(None, None)`` (terminal)."""

    slots = state.slots
    op = instr.op

    if op == "acquire":
        handle, target = instr.handle, instr.slot
        if state.owned_slot(handle) is not None:
            return R_ACQUIRE_ALREADY_OWNED, None
        if state.occupied(target):
            return R_ACQUIRE_SLOT_OCCUPIED, None
        return None, state.with_slot(target, ("own", handle))

    if op == "move":
        handle, target = instr.handle, instr.to
        source = state.owned_slot(handle)
        if source is None:
            return R_MOVE_NOT_OWNED, None
        if state.has_alias(handle):
            return R_MOVE_WHILE_BORROWED, None
        if state.occupied(target):
            return R_MOVE_SLOT_OCCUPIED, None
        moved = state.with_slot(source, None).with_slot(target, ("own", handle))
        return None, moved

    if op == "borrow":
        handle, target = instr.handle, instr.slot
        if state.owned_slot(handle) is None:
            return R_BORROW_NOT_OWNED, None
        if state.occupied(target):
            return R_BORROW_SLOT_OCCUPIED, None
        return None, state.with_slot(target, ("borrow", handle))

    if op == "end_borrow":
        handle, target = instr.handle, instr.slot
        if slots[target] != ("borrow", handle):
            return R_END_BORROW_NO_LIVE, None
        return None, state.with_slot(target, None)

    if op == "destroy":
        handle = instr.handle
        source = state.owned_slot(handle)
        if source is None:
            return R_DESTROY_NOT_OWNED, None
        if state.has_alias(handle):
            return R_DESTROY_WHILE_BORROWED, None
        return None, state.with_slot(source, None)

    if op == EXIT_OP:
        if not state.settled():
            return R_EXIT_UNSETTLED, None
        return None, None

    # jump / throw / branch: the state is carried unchanged.
    return None, state


# --- search -----------------------------------------------------------------


def analyze(program: Program, *, max_states: int = DEFAULT_MAX_STATES) -> Verdict:
    """Explore every reachable ``(instruction, state)`` pair and return a verdict.

    Raises ``AnalysisLimitError`` (fail closed) if more than ``max_states``
    pairs are discovered.
    """

    if max_states < 1:
        raise ValueError("max_states must be >= 1")

    initial = State.initial(program.slot_count)
    start = (program.entry, initial)

    visited: set[tuple[int, State]] = {start}
    frontier: list[tuple[int, State, tuple[int, ...]]] = [
        (program.entry, initial, (program.entry,))
    ]

    while frontier:
        # All frontier entries share this level's path length; sorting by the
        # id sequence makes the first discovery of a pair the lexicographically
        # smallest shortest path to it.
        frontier.sort(key=lambda item: item[2])
        violations: list[tuple[tuple[int, ...], str]] = []
        next_frontier: list[tuple[int, State, tuple[int, ...]]] = []

        for instruction_id, state, path in frontier:
            instr = program.by_id[instruction_id]
            rule, next_state = _transition(instr, state)
            if rule is not None:
                violations.append((path, rule))
                continue
            if next_state is None:  # clean exit, terminal
                continue
            for successor in sorted(instr.next):
                key = (successor, next_state)
                if key in visited:
                    continue
                visited.add(key)
                if len(visited) > max_states:
                    raise AnalysisLimitError(
                        f"state space exceeded {max_states} (instruction, state) "
                        "pairs without a verdict"
                    )
                next_frontier.append((successor, next_state, path + (successor,)))

        if violations:
            path, rule = min(violations, key=lambda item: item[0])
            return Rejection(
                path=path,
                rule=rule,
                violation=Violation(rule=rule, instruction=path[-1]),
            )

        frontier = next_frontier

    reachable = frozenset(instruction_id for instruction_id, _ in visited)
    return Acceptance(reachable_instructions=reachable)


def analyze_source(source: object, *, max_states: int = DEFAULT_MAX_STATES) -> Verdict:
    """Validate a decoded program document and analyze it."""

    return analyze(parse_program(source), max_states=max_states)


def format_verdict(verdict: Verdict) -> str:
    return verdict.describe()
