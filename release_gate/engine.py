"""Pure in-memory simulation and classification comparison.

A *run* is one concrete legal path. It is represented as a pair
``(current_state, returned_tuple)`` so that two explorations that merge in the
same state but have produced different public return strings stay distinct:
the whole return tuple must be explainable by *one* legal path.

Between every two queries (and before the first / after the last) the closure
of all enabled internal events is expanded in every possible interleaving.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, List, Sequence, Tuple

from .errors import GateSimError, GateValidationError
from .state_machine import HIDDEN, MAX_QUERIES, Classification, StateMachine

Run = Tuple[str, Tuple[object, ...]]


@dataclass(frozen=True)
class StepView:
    """Everything the visitor terminal may observe after one approved query."""

    step: int
    query: str
    visible_values: FrozenSet[object]
    feasible_returns: FrozenSet[Tuple[object, ...]]
    possible_states: FrozenSet[str]


@dataclass(frozen=True)
class ProgressRecord:
    """Public progress record produced by one classification on one sequence."""

    classification: str
    query_sequence: Tuple[str, ...]
    steps: Tuple[StepView, ...]
    feasible_full_returns: FrozenSet[Tuple[object, ...]]
    possible_initial_states: FrozenSet[str]
    possible_final_states: FrozenSet[str]


def internal_closure(machine: StateMachine, belief: FrozenSet[str]) -> FrozenSet[str]:
    """Expand every interleaving of enabled concurrent internal events.

    Internal events are treated as *may* events: the closure always contains
    the input states (an event need not fire) plus every state reachable by
    zero or more internal transitions. Cycles terminate because the state set
    is finite (at most 20 states).
    """
    reachable = set(belief)
    frontier = list(belief)
    while frontier:
        current = frontier.pop()
        for nxt in machine.internal_successors(current):
            if nxt not in reachable:
                reachable.add(nxt)
                frontier.append(nxt)
    return frozenset(reachable)


def _validate_belief(
    machine: StateMachine, classification: Classification
) -> FrozenSet[str]:
    classification.validate_against(machine)
    return frozenset(classification.initial_belief)


def simulate(
    machine: StateMachine,
    classification: Classification,
    query_sequence: Sequence[str],
) -> ProgressRecord:
    """Run one approved query test sequence under one restricted classification.

    Raises :class:`GateValidationError` for malformed inputs and
    :class:`GateSimError` if the sequence contains an unapproved query label.
    """
    sequence = tuple(query_sequence)
    if len(sequence) > MAX_QUERIES:
        raise GateValidationError(
            f"at most {MAX_QUERIES} queries are supported, got {len(sequence)}"
        )
    unknown_queries = [q for q in sequence if q not in machine.query_labels]
    if unknown_queries:
        raise GateSimError(
            f"query labels not approved for this machine: {unknown_queries}"
        )

    initial_belief = _validate_belief(machine, classification)

    # One run per plausible starting state; no return has been observed yet.
    runs: set[Run] = {(state, ()) for state in initial_belief}
    # Internal events may already fire before the first query.
    runs = _expand_internal(machine, runs)

    step_views: List[StepView] = []
    for index, query in enumerate(sequence, start=1):
        runs = _apply_query(machine, runs, query)
        # Concurrent internal events may interleave before the next query.
        runs = _expand_internal(machine, runs)

        possible_states = frozenset(state for state, _ in runs)
        visible = frozenset(
            machine.public_result(state) for state in possible_states
        )
        feasible_returns = frozenset(returned for _, returned in runs)
        step_views.append(
            StepView(
                step=index,
                query=query,
                visible_values=visible,
                feasible_returns=feasible_returns,
                possible_states=possible_states,
            )
        )

    full_returns = frozenset(returned for _, returned in runs)
    final_states = frozenset(state for state, _ in runs)
    return ProgressRecord(
        classification=classification.name,
        query_sequence=sequence,
        steps=tuple(step_views),
        feasible_full_returns=full_returns,
        possible_initial_states=initial_belief,
        possible_final_states=final_states,
    )


def _apply_query(
    machine: StateMachine, runs: FrozenSet[Run], query: str
) -> FrozenSet[Run]:
    next_runs: set[Run] = set()
    for state, returned in runs:
        successors = machine.successors(state, query)
        if not successors:
            # A legal path that cannot answer this query stops here and does
            # not produce a return for it.
            continue
        for nxt in successors:
            next_runs.add((nxt, returned + (machine.public_result(nxt),)))
    return frozenset(next_runs)


def _expand_internal(
    machine: StateMachine, runs: FrozenSet[Run]
) -> FrozenSet[Run]:
    """Expand internal-event interleavings without adding visible returns."""
    result: set[Run] = set()
    for state, returned in runs:
        for reached in internal_closure(machine, frozenset({state})):
            result.add((reached, returned))
    return frozenset(result)
