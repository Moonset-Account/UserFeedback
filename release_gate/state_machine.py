"""In-memory synthetic state machine and restricted initial classifications.

The machine is an NFA-like transition system with two disjoint kinds of labels:

* query labels are the labels of the *approved query test sequence*: each query
  is driven by the visitor terminal and may have several successors;
* internal event labels are *concurrent internal events*: between two queries
  the closure of every enabled internal event is taken, in every possible
  interleaving.

Only terminal states publish a result. The sentinel :data:`HIDDEN` stands for
a non-terminal state whose progress must not leave the isolation room.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import AbstractSet, FrozenSet, Mapping, Tuple

from .errors import GateValidationError

MAX_STATES = 20
MAX_QUERIES = 12


class _Hidden:
    """Singleton marker meaning 'this state publishes nothing'."""

    _instance = None

    def __new__(cls) -> "_Hidden":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "HIDDEN"

    def __str__(self) -> str:
        return "<hidden>"

    def __bool__(self) -> bool:
        return False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Hidden)

    def __hash__(self) -> int:
        return hash("_Hidden")


HIDDEN = _Hidden()


@dataclass(frozen=True)
class StateMachine:
    """Immutable synthetic transition system used for acceptance checks.

    ``transitions`` maps ``(source, label)`` to a non-empty tuple of successor
    state ids. ``terminal_results`` maps a terminal state id to the single
    public progress value it is allowed to disclose; every other state is
    implicitly non-terminal and publishes :data:`HIDDEN`.
    """

    states: FrozenSet[str]
    initial_states: FrozenSet[str]
    query_labels: FrozenSet[str]
    internal_events: FrozenSet[str]
    transitions: Mapping[Tuple[str, str], Tuple[str, ...]]
    terminal_results: Mapping[str, object]
    _internal_adjacency: Mapping[str, Tuple[str, ...]] = field(
        init=False, repr=False
    )

    def __init__(
        self,
        states: AbstractSet[str],
        initial_states: AbstractSet[str],
        query_labels: AbstractSet[str],
        internal_events: AbstractSet[str],
        transitions: Mapping[Tuple[str, str], Tuple[str, ...]],
        terminal_results: Mapping[str, object],
    ) -> None:
        states_f = frozenset(states)
        initial_f = frozenset(initial_states)
        query_f = frozenset(query_labels)
        internal_f = frozenset(internal_events)
        transitions_f = MappingProxyType(
            {
                (str(src), str(label)): tuple(targets)
                for (src, label), targets in transitions.items()
            }
        )
        terminals_f = MappingProxyType(dict(terminal_results))

        if not states_f:
            raise GateValidationError("state machine must have at least one state")
        if len(states_f) > MAX_STATES:
            raise GateValidationError(
                f"at most {MAX_STATES} states are supported, got {len(states_f)}"
            )
        if not initial_f:
            raise GateValidationError("initial_states must not be empty")
        unknown_initial = initial_f - states_f
        if unknown_initial:
            raise GateValidationError(
                f"initial states not declared in states: {sorted(unknown_initial)}"
            )
        overlap = query_f & internal_f
        if overlap:
            raise GateValidationError(
                f"labels must be either queries or internal events, overlap: "
                f"{sorted(overlap)}"
            )
        known_labels = query_f | internal_f
        for (src, label), targets in transitions_f.items():
            if src not in states_f:
                raise GateValidationError(
                    f"transition source {src!r} is not a declared state"
                )
            if label not in known_labels:
                raise GateValidationError(
                    f"transition label {label!r} is neither an approved query "
                    "nor an internal event"
                )
            if not targets:
                raise GateValidationError(
                    f"transition {(src, label)!r} has no successors"
                )
            bad_targets = [t for t in targets if t not in states_f]
            if bad_targets:
                raise GateValidationError(
                    f"transition {(src, label)!r} targets unknown states: {bad_targets}"
                )
        for state in terminals_f:
            if state not in states_f:
                raise GateValidationError(
                    f"terminal result for unknown state {state!r}"
                )
            try:
                hash(terminals_f[state])
            except TypeError as exc:
                raise GateValidationError(
                    f"public result of terminal {state!r} must be hashable"
                ) from exc

        adjacency: dict[str, list[str]] = {s: [] for s in states_f}
        for (src, label), targets in transitions_f.items():
            if label in internal_f:
                adjacency[src].extend(targets)
        adjacency_f = MappingProxyType(
            {s: tuple(dict.fromkeys(ts)) for s, ts in adjacency.items()}
        )

        object.__setattr__(self, "states", states_f)
        object.__setattr__(self, "initial_states", initial_f)
        object.__setattr__(self, "query_labels", query_f)
        object.__setattr__(self, "internal_events", internal_f)
        object.__setattr__(self, "transitions", transitions_f)
        object.__setattr__(self, "terminal_results", terminals_f)
        object.__setattr__(self, "_internal_adjacency", adjacency_f)

    def successors(self, state: str, label: str) -> Tuple[str, ...]:
        """Return the successors of ``state`` under ``label`` (empty if none)."""
        return self.transitions.get((state, label), ())

    def internal_successors(self, state: str) -> Tuple[str, ...]:
        """Return every state reachable from ``state`` by one internal event."""
        return self._internal_adjacency.get(state, ())

    def public_result(self, state: str) -> object:
        """Return the contract-allowed public result of ``state``."""
        return self.terminal_results.get(state, HIDDEN)

    def is_terminal(self, state: str) -> bool:
        return state in self.terminal_results


@dataclass(frozen=True)
class Classification:
    """A restricted initial classification: the set of states a terminal may
    plausibly start in before release."""

    name: str
    initial_belief: FrozenSet[str]

    def __init__(self, name: str, initial_belief: AbstractSet[str]) -> None:
        if not name:
            raise GateValidationError("classification name must not be empty")
        belief = frozenset(initial_belief)
        if not belief:
            raise GateValidationError(
                f"classification {name!r} must allow at least one initial state"
            )
        object.__setattr__(self, "name", str(name))
        object.__setattr__(self, "initial_belief", belief)

    def validate_against(self, machine: StateMachine) -> None:
        unknown = self.initial_belief - machine.states
        if unknown:
            raise GateValidationError(
                f"classification {self.name!r} contains unknown states: "
                f"{sorted(unknown)}"
            )
        outside = self.initial_belief - machine.initial_states
        if outside:
            raise GateValidationError(
                f"classification {self.name!r} is not a subset of the machine's "
                f"initial states: {sorted(outside)}"
            )
