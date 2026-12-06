"""Exact steady-state solver for the multi-class loss system.

The gateway is a continuous-time Markov chain whose states are the vectors
``n = (n_1, ..., n_k)`` of in-flight requests per class.  Only states
reachable from the empty gateway are considered (enumerated by BFS over
admitted arrivals).  Because the emergency headroom makes the admission
policy state-dependent in a non-product-form way, the stationary
distribution is obtained by solving the global balance equations

    pi Q = 0,   sum(pi) = 1

exactly with rational arithmetic (Gauss-Jordan over ``Fraction``).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, Iterator, List, Sequence, Tuple

from .model import Capacity, Headroom, NORMAL, RequestClass

State = Tuple[int, ...]


def resource_usage(state: State, classes: Sequence[RequestClass]) -> Tuple[int, int]:
    """Total (connections, slots) held in ``state``."""
    connections = 0
    slots = 0
    for count, cls in zip(state, classes):
        connections += count * cls.connections
        slots += count * cls.slots
    return connections, slots


def admitted(
    state: State,
    index: int,
    classes: Sequence[RequestClass],
    capacity: Capacity,
    headroom: Headroom,
) -> bool:
    """Whether a class-``index`` arrival is admitted in ``state``.

    Normal classes must leave the emergency headroom free *after* their own
    admission; emergency classes may use the full capacity.
    """
    cls = classes[index]
    used_conn, used_slots = resource_usage(state, classes)
    limit_conn = capacity.connections
    limit_slots = capacity.slots
    if cls.kind == NORMAL:
        limit_conn -= headroom.connections
        limit_slots -= headroom.slots
    return (
        used_conn + cls.connections <= limit_conn
        and used_slots + cls.slots <= limit_slots
    )


def reachable_states(
    classes: Sequence[RequestClass],
    capacity: Capacity,
    headroom: Headroom,
) -> List[State]:
    """All states reachable from the empty gateway, sorted.

    Every reachable path ends with an admitted arrival, so a BFS over
    arrival transitions from the origin suffices.  Classes with a zero
    arrival rate never enter the system and stay at count 0.
    """
    start = (0,) * len(classes)
    seen = {start}
    queue: deque[State] = deque([start])
    while queue:
        state = queue.popleft()
        for i, cls in enumerate(classes):
            if cls.arrival_rate == 0:
                continue
            if not admitted(state, i, classes, capacity, headroom):
                continue
            nxt = list(state)
            nxt[i] += 1
            nxt = tuple(nxt)
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return sorted(seen)


def transitions(
    state: State,
    classes: Sequence[RequestClass],
    capacity: Capacity,
    headroom: Headroom,
) -> Iterator[Tuple[State, Fraction]]:
    """Yield ``(next_state, rate)`` for every transition out of ``state``."""
    for i, cls in enumerate(classes):
        if cls.arrival_rate > 0 and admitted(state, i, classes, capacity, headroom):
            nxt = list(state)
            nxt[i] += 1
            yield tuple(nxt), cls.arrival_rate
        count = state[i]
        if count > 0:
            nxt = list(state)
            nxt[i] -= 1
            yield tuple(nxt), cls.service_rate * count


def _gauss_jordan(A: List[List[Fraction]], b: List[Fraction]) -> List[Fraction]:
    """Solve the square system ``A x = b`` exactly with rational arithmetic."""
    n = len(A)
    for col in range(n):
        pivot = None
        for r in range(col, n):
            if A[r][col] != 0:
                pivot = r
                break
        if pivot is None:
            raise ArithmeticError("singular balance system")
        A[col], A[pivot] = A[pivot], A[col]
        b[col], b[pivot] = b[pivot], b[col]
        inv = 1 / A[col][col]
        prow = A[col]
        for c in range(col, n):
            prow[c] *= inv
        b[col] *= inv
        for r in range(n):
            if r != col and A[r][col] != 0:
                factor = A[r][col]
                row = A[r]
                for c in range(col, n):
                    row[c] -= factor * prow[c]
                b[r] -= factor * b[col]
    return b


def stationary_weights(
    classes: Sequence[RequestClass],
    capacity: Capacity,
    headroom: Headroom,
    states: Sequence[State] | None = None,
) -> List[Fraction]:
    """Exact stationary probability of each state (same order as ``states``)."""
    if states is None:
        states = reachable_states(classes, capacity, headroom)
    n = len(states)
    index = {s: k for k, s in enumerate(states)}
    # Row m of A is the balance equation for state m:
    #   sum_k pi_k * rate(k -> m)  -  pi_m * out_rate(m)  =  0
    A = [[Fraction(0)] * n for _ in range(n)]
    b = [Fraction(0)] * n
    for si, s in enumerate(states):
        out_rate = Fraction(0)
        for nxt, rate in transitions(s, classes, capacity, headroom):
            ti = index[nxt]
            A[ti][si] += rate
            out_rate += rate
        A[si][si] -= out_rate
    # Replace the last (redundant) equation with normalisation.
    A[n - 1] = [Fraction(1)] * n
    b[n - 1] = Fraction(1)
    return _gauss_jordan(A, b)


@dataclass(frozen=True)
class StateWeight:
    """One reachable state and its exact steady-state probability."""

    state: State
    weight: Fraction


@dataclass(frozen=True)
class Evaluation:
    """Steady-state evaluation of one candidate capacity.

    ``weights`` exposes the full stationary distribution so a reviewer can
    independently check probability conservation (weights sum to 1 and every
    state balances inflow against outflow).
    """

    classes: Tuple[RequestClass, ...]
    capacity: Capacity
    headroom: Headroom
    blocking: Dict[str, Fraction]
    mean_connections: Fraction
    mean_slots: Fraction
    weights: Tuple[StateWeight, ...]

    def total_probability(self) -> Fraction:
        return sum((w.weight for w in self.weights), Fraction(0))

    def balance_residuals(self) -> Dict[State, Fraction]:
        """Inflow minus outflow of probability for every state (all zero)."""
        inflow: Dict[State, Fraction] = {w.state: Fraction(0) for w in self.weights}
        outflow: Dict[State, Fraction] = {w.state: Fraction(0) for w in self.weights}
        prob = {w.state: w.weight for w in self.weights}
        for w in self.weights:
            for nxt, rate in transitions(
                w.state, self.classes, self.capacity, self.headroom
            ):
                flow = prob[w.state] * rate
                outflow[w.state] += flow
                inflow[nxt] += flow
        return {s: inflow[s] - outflow[s] for s in inflow}

    def verify_conservation(self) -> bool:
        """True iff weights sum to 1 and every state satisfies balance."""
        return self.total_probability() == 1 and all(
            r == 0 for r in self.balance_residuals().values()
        )


def evaluate_capacity(
    classes: Sequence[RequestClass],
    capacity: Capacity,
    headroom: Headroom | None = None,
) -> Evaluation:
    """Evaluate one candidate capacity exactly.

    Returns per-class blocking probabilities (by PASTA, the steady-state
    probability that an arrival of the class finds a state where it would be
    rejected), mean resource occupancy, and the full state weights.
    """
    classes = tuple(classes)
    headroom = headroom if headroom is not None else Headroom(0, 0)
    names = [c.name for c in classes]
    if len(set(names)) != len(names):
        raise ValueError("class names must be unique")
    states = reachable_states(classes, capacity, headroom)
    probs = stationary_weights(classes, capacity, headroom, states)
    weights = tuple(StateWeight(s, p) for s, p in zip(states, probs))

    blocking: Dict[str, Fraction] = {}
    for i, cls in enumerate(classes):
        blocked = Fraction(0)
        for s, p in zip(states, probs):
            if not admitted(s, i, classes, capacity, headroom):
                blocked += p
        blocking[cls.name] = blocked

    mean_conn = Fraction(0)
    mean_slots = Fraction(0)
    for s, p in zip(states, probs):
        used_conn, used_slots = resource_usage(s, classes)
        mean_conn += p * used_conn
        mean_slots += p * used_slots

    return Evaluation(
        classes=classes,
        capacity=capacity,
        headroom=headroom,
        blocking=blocking,
        mean_connections=mean_conn,
        mean_slots=mean_slots,
        weights=weights,
    )
