"""Progress tracking over a two-dimensional product-order clock.

The tracker reads a small operator graph (operators plus per-edge time
transforms), the set of unprocessed in-flight messages, and the sending
capabilities operators still hold.  It answers three questions:

* Which times, summarised as a *minimal antichain*, may still arrive at an
  output operator?
* Can a set of recorded results be finally sealed, and if not, which results
  can already be released?
* Can a message be *settled atomically* together with the work it derives?
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .errors import (
    CapabilityViolation,
    DuplicateEdge,
    FeedbackError,
    GraphError,
    OutOfBoundsError,
    ProjectionLimitError,
    TrackerStateError,
    UnknownCapability,
    UnknownMessage,
    UnknownOperator,
)
from .model import (
    FUTURE,
    Antichain,
    Capability,
    Edge,
    Message,
    Time,
    TimeBounds,
)

__all__ = ["Result", "Settlement", "SealReport", "ProgressTracker"]


@dataclass(frozen=True, order=True)
class Result:
    """A message that was delivered to a declared output at ``time``."""

    output: str
    time: Time
    message_id: int


@dataclass(frozen=True)
class Settlement:
    """The single event that delivers a message and derives its follow-up work.

    ``derived`` messages and ``results`` are committed together with the
    removal of the settled message; there is no observable state in which the
    delivery happened but its derived work did not (or vice versa).  If any
    derived time is out of the finite bound it is dropped and listed in
    ``dropped`` -- it is never created.
    """

    message_id: int
    delivered: Message
    results: Tuple[Result, ...]
    derived: Tuple[Tuple[int, Message], ...]
    dropped: Tuple[Tuple[Edge, Time], ...]


@dataclass(frozen=True)
class SealReport:
    """The outcome of asking whether a set of results can be sealed.

    A result is *released* when no future arrival can still happen at or before
    its time and the result itself lies within ``bound``.  The output is
    *sealed* only when the pending antichain is empty and every result was
    released.

    ``blocking`` lists the pending times that stand in the way and ``reasons``
    explains each withheld result.
    """

    output: str
    bound: Time
    pending: Antichain
    sealed: bool
    released: Tuple[Result, ...]
    withheld: Tuple[Result, ...]
    blocking: Tuple[Time, ...]
    reasons: Tuple[Tuple[Result, str], ...]

    @property
    def partial(self) -> bool:
        """True when some but not all results could be released."""
        return bool(self.released) and bool(self.withheld)

    @property
    def released_times(self) -> Tuple[Time, ...]:
        return tuple(r.time for r in self.released)

    @property
    def withheld_times(self) -> Tuple[Time, ...]:
        return tuple(r.time for r in self.withheld)

    def reason_for(self, result: Result) -> Optional[str]:
        for r, reason in self.reasons:
            if r == result:
                return reason
        return None


class ProgressTracker:
    """Incremental progress tracker for a small two-dimensional operator graph."""

    def __init__(
        self,
        bounds: "TimeBounds | Time",
        *,
        max_states: int = 200_000,
    ) -> None:
        if isinstance(bounds, Time):
            bounds = TimeBounds(FUTURE, bounds)
        if not isinstance(bounds, TimeBounds):
            raise TypeError("bounds must be a TimeBounds or an upper-bound Time")
        if max_states < 1:
            raise ValueError("max_states must be >= 1")
        self._bounds = bounds
        self._max_states = max_states
        self._operators: Set[str] = set()
        self._edges: List[Edge] = []
        self._out_edges: Dict[str, List[Edge]] = {}
        self._edge_keys: Set[Tuple[str, str, Tuple[int, int], bool]] = set()
        self._outputs: Set[str] = set()
        self._messages: Dict[int, Message] = {}
        self._next_message_id = 1
        self._results: Dict[str, List[Result]] = {}
        self._capabilities: Dict[str, Dict[str, Capability]] = {}
        self._dropped: List[Tuple[Message, str]] = []

    # -- graph ----------------------------------------------------------
    @property
    def bounds(self) -> TimeBounds:
        return self._bounds

    @property
    def upper(self) -> Time:
        return self._bounds.upper

    @property
    def operators(self) -> Tuple[str, ...]:
        return tuple(sorted(self._operators))

    @property
    def edges(self) -> Tuple[Edge, ...]:
        return tuple(self._edges)

    @property
    def outputs(self) -> Tuple[str, ...]:
        return tuple(sorted(self._outputs))

    def add_operator(self, name: str) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("operator name must be a non-empty string")
        self._operators.add(name)

    def declare_output(self, name: str) -> None:
        self._require_operator(name)
        self._outputs.add(name)

    def add_edge(self, edge: Edge) -> Edge:
        """Add an edge, keeping the graph acyclic except for feedback edges.

        A ``feedback`` edge must close a cycle that already exists, and a normal
        edge must not close one.  Both rules keep the only cycles in the graph
        explicit.
        """
        self.add_operator(edge.source)
        self.add_operator(edge.target)
        key = (edge.source, edge.target, edge.delta, edge.feedback)
        if key in self._edge_keys:
            raise DuplicateEdge(
                f"edge {edge.source}->{edge.target} with delta {edge.delta} "
                f"(feedback={edge.feedback}) already exists"
            )
        if edge.feedback:
            # A feedback self-loop closes the cycle trivially; any other
            # feedback edge must complete an existing path back to its source.
            if edge.source != edge.target and not self._reaches(
                edge.target, edge.source
            ):
                raise FeedbackError(
                    f"feedback edge {edge.source}->{edge.target} does not close "
                    "a cycle in the current graph"
                )
        elif self._reaches(edge.target, edge.source):
            raise FeedbackError(
                f"edge {edge.source}->{edge.target} closes a cycle; mark it "
                "feedback=True"
            )
        self._edges.append(edge)
        self._edge_keys.add(key)
        self._out_edges.setdefault(edge.source, []).append(edge)
        return edge

    def add_edges(self, edges: Iterable[Edge]) -> None:
        for edge in edges:
            self.add_edge(edge)

    def out_edges(self, operator: str) -> Tuple[Edge, ...]:
        self._require_operator(operator)
        return tuple(self._out_edges.get(operator, ()))

    def _reaches(self, start: str, goal: str) -> bool:
        stack = [start]
        seen = {start}
        while stack:
            node = stack.pop()
            if node == goal:
                return True
            for edge in self._out_edges.get(node, ()):
                if edge.target not in seen:
                    seen.add(edge.target)
                    stack.append(edge.target)
        return False

    def _require_operator(self, name: str) -> None:
        if name not in self._operators:
            raise UnknownOperator(f"unknown operator {name!r}")

    # -- messages -------------------------------------------------------
    def add_message(
        self, message: Message, *, out_of_bounds: str = "discard"
    ) -> Optional[int]:
        """Read in an unprocessed message.

        A message whose time exceeds the finite two-dimensional upper bound is
        discarded: ``None`` is returned and the message is recorded in
        :attr:`dropped`.  ``out_of_bounds="raise"`` turns that into an
        :class:`OutOfBoundsError` instead.
        """
        if out_of_bounds not in ("discard", "raise"):
            raise ValueError("out_of_bounds must be 'discard' or 'raise'")
        self._require_operator(message.source)
        self._require_operator(message.target)
        if not any(
            edge.source == message.source and edge.target == message.target
            for edge in self._edges
        ):
            raise GraphError(
                f"no edge {message.source}->{message.target} for the message"
            )
        if not self._bounds.clamps(message.time):
            reason = f"time {message.time} exceeds upper bound {self._bounds.upper}"
            if out_of_bounds == "raise":
                raise OutOfBoundsError(reason)
            self._dropped.append((message, reason))
            return None
        message_id = self._next_message_id
        self._next_message_id += 1
        self._messages[message_id] = message
        return message_id

    def add_messages(
        self, messages: Iterable[Message], *, out_of_bounds: str = "discard"
    ) -> Tuple[Optional[int], ...]:
        return tuple(
            self.add_message(message, out_of_bounds=out_of_bounds)
            for message in messages
        )

    def message(self, message_id: int) -> Message:
        try:
            return self._messages[message_id]
        except KeyError:
            raise UnknownMessage(f"no unprocessed message with id {message_id}")

    def unprocessed(self) -> Tuple[Tuple[int, Message], ...]:
        return tuple(sorted(self._messages.items()))

    def remove_message(self, message_id: int) -> Message:
        """Cancel an in-flight message without delivering it.

        This is how a lingering arrival point is deleted from the future: the
        message never arrives, so neither does any work it would have derived.
        """
        message = self.message(message_id)
        del self._messages[message_id]
        return message

    @property
    def dropped(self) -> Tuple[Tuple[Message, str], ...]:
        return tuple(self._dropped)

    # -- capabilities ---------------------------------------------------
    def add_capability(self, cap_id: str, capability: Capability) -> Capability:
        if not isinstance(cap_id, str) or not cap_id:
            raise ValueError("capability id must be a non-empty string")
        self._require_operator(capability.operator)
        held = self._capabilities.setdefault(capability.operator, {})
        if cap_id in held:
            raise TrackerStateError(f"capability id {cap_id!r} is already held")
        held[cap_id] = capability
        return capability

    def capability(self, cap_id: str, operator: str) -> Capability:
        held = self._capabilities.get(operator, {})
        try:
            return held[cap_id]
        except KeyError:
            raise UnknownCapability(
                f"operator {operator!r} holds no capability {cap_id!r}"
            )

    def capabilities(self, operator: str) -> Tuple[Tuple[str, Capability], ...]:
        self._require_operator(operator)
        held = self._capabilities.get(operator, {})
        return tuple((cap_id, held[cap_id]) for cap_id in sorted(held))

    def degrade_capability(
        self,
        cap_id: str,
        operator: str,
        *,
        time: Optional[Time] = None,
        clamp: Optional[Time] = None,
    ) -> Capability:
        """Narrow a capability's interval; it may only send times inside it."""
        cap = self.capability(cap_id, operator)
        if cap.released:
            raise TrackerStateError(f"capability {cap_id!r} is released")
        narrowed = cap.degrade(time=time, clamp=clamp)
        self._capabilities[operator][cap_id] = narrowed
        return narrowed

    def split_capability(
        self, cap_id: str, operator: str, pieces: int = 2
    ) -> Tuple[str, ...]:
        """Replace a capability by ``pieces`` children.

        No child's interval is wider than the parent's, so splitting can only
        preserve or reduce the times the operator may still generate.
        """
        cap = self.capability(cap_id, operator)
        if cap.released:
            raise TrackerStateError(f"capability {cap_id!r} is released")
        children = cap.split(pieces)
        held = self._capabilities[operator]
        child_ids = tuple(f"{cap_id}/{index}" for index in range(len(children)))
        for child_id in child_ids:
            if child_id in held:
                raise TrackerStateError(
                    f"split would collide on capability id {child_id!r}"
                )
        del held[cap_id]
        for child_id, child in zip(child_ids, children):
            held[child_id] = child
        return child_ids

    def release_capability(self, cap_id: str, operator: str) -> Capability:
        """Release a capability; it can send nothing afterwards."""
        cap = self.capability(cap_id, operator)
        released = cap.release()
        self._capabilities[operator][cap_id] = released
        return released

    def _entitled(self, operator: str, time: Time) -> bool:
        return any(cap.permits(time) for _, cap in self.capabilities(operator))

    # -- settlement -----------------------------------------------------
    def settle(self, message_id: int) -> Settlement:
        """Deliver a message and derive its follow-up work as one atomic event.

        Every derived message must be entitled by a capability of the operator
        that produces it.  Out-of-bound derived times are dropped.  If any
        derived time is not entitled, the whole event is refused with
        :class:`CapabilityViolation` and the tracker is left untouched.
        """
        message = self.message(message_id)
        if not self._bounds.clamps(message.time):
            raise OutOfBoundsError(
                f"message {message_id} time {message.time} exceeds bound "
                f"{self._bounds.upper}"
            )
        derived_plan: List[Tuple[Edge, Time]] = []
        dropped: List[Tuple[Edge, Time]] = []
        for edge in self._out_edges.get(message.target, ()):
            follow = edge.transform(message.time)
            if not self._bounds.clamps(follow):
                dropped.append((edge, follow))
                continue
            derived_plan.append((edge, follow))

        for _, follow in derived_plan:
            if not self._entitled(message.target, follow):
                raise CapabilityViolation(
                    f"operator {message.target!r} holds no capability entitled "
                    f"to generate time {follow}"
                )

        # Commit: one event, all effects.
        derived: List[Tuple[int, Message]] = []
        for edge, follow in derived_plan:
            child_id = self._next_message_id
            self._next_message_id += 1
            child = Message(source=edge.source, target=edge.target, time=follow)
            self._messages[child_id] = child
            derived.append((child_id, child))

        results: List[Result] = []
        if message.target in self._outputs:
            result = Result(
                output=message.target,
                time=message.time,
                message_id=message_id,
            )
            results.append(result)
            self._results.setdefault(message.target, []).append(result)

        del self._messages[message_id]
        return Settlement(
            message_id=message_id,
            delivered=message,
            results=tuple(results),
            derived=tuple(derived),
            dropped=tuple(dropped),
        )

    # -- future projection ---------------------------------------------
    def _reachable_arrivals(
        self, start_node: str, start_time: Time, output: str
    ) -> Set[Time]:
        arrivals: Set[Time] = set()
        if start_node == output:
            arrivals.add(start_time)
        seen: Set[Tuple[str, Time]] = {(start_node, start_time)}
        queue: Deque[Tuple[str, Time]] = deque([(start_node, start_time)])
        expanded = 0
        while queue:
            node, time = queue.popleft()
            expanded += 1
            if expanded > self._max_states:
                raise ProjectionLimitError(
                    f"future projection exceeded {self._max_states} states; "
                    "shrink the two-dimensional upper bound"
                )
            for edge in self._out_edges.get(node, ()):
                follow = edge.transform(time)
                if not self._bounds.clamps(follow):
                    continue  # out-of-bound times are discarded
                if not self._entitled(node, follow):
                    continue  # no capability may generate that time
                if edge.target == output:
                    arrivals.add(follow)
                state = (edge.target, follow)
                if state in seen:
                    continue
                seen.add(state)
                queue.append(state)
        return arrivals

    def pending(self, output: str) -> Antichain:
        """Minimal antichain of times that may still arrive at ``output``.

        The projection starts from every unprocessed message, follows each edge
        whose producing operator is entitled to send the transformed time,
        discards out-of-bound times, and returns the minimal frontier of the
        resulting arrival set.  The empty antichain means nothing can still
        arrive at ``output``.
        """
        self._require_operator(output)
        arrivals: Set[Time] = set()
        for _, message in self.unprocessed():
            arrivals |= self._reachable_arrivals(
                message.target, message.time, output
            )
        return Antichain(arrivals)

    # -- results and sealing -------------------------------------------
    def results(self, output: str) -> Tuple[Result, ...]:
        self._require_operator(output)
        return tuple(
            sorted(
                self._results.get(output, ()),
                key=lambda r: (r.time, r.message_id),
            )
        )

    def seal(
        self,
        output: str,
        bound: Time,
        *,
        pending: Optional[Antichain] = None,
        results: Optional[Sequence[Result]] = None,
    ) -> SealReport:
        """Decide whether a set of results can be finally sealed at ``bound``.

        A result is released when no pending arrival can still happen at or
        before its time and it lies within ``bound``.  The set is sealed only
        when the pending antichain is empty and every result was released.

        ``pending`` may be supplied to evaluate sealing against a reduced future
        antichain, for example after deleting one lingering point with
        :meth:`progress_tracker.model.Antichain.drop`.  ``results`` restricts
        the check to a given set of results (default: every recorded result of
        ``output``).
        """
        self._require_operator(output)
        if not isinstance(bound, Time):
            raise TypeError("sealing bound must be a Time")
        future = self.pending(output) if pending is None else pending
        if not isinstance(future, Antichain):
            raise TypeError("pending must be an Antichain")
        candidates = (
            self.results(output) if results is None else tuple(results)
        )

        released: List[Result] = []
        withheld: List[Result] = []
        blocking: Set[Time] = set(future.times)
        reasons: List[Tuple[Result, str]] = []

        for result in candidates:
            blockers = future.elements_below(result.time)
            over_bound = not result.time.leq(bound)
            if blockers or over_bound:
                withheld.append(result)
                blocking.update(blockers)
                why: List[str] = []
                if over_bound:
                    why.append(f"result time {result.time} exceeds bound {bound}")
                if blockers:
                    why.append(
                        "future arrival at "
                        + ", ".join(str(b) for b in blockers)
                    )
                reasons.append((result, "; ".join(why)))
            else:
                released.append(result)

        sealed = not future and not withheld

        return SealReport(
            output=output,
            bound=bound,
            pending=future,
            sealed=sealed,
            released=tuple(released),
            withheld=tuple(withheld),
            blocking=tuple(sorted(blocking)),
            reasons=tuple(reasons),
        )

    def can_seal(
        self,
        output: str,
        bound: Time,
        *,
        pending: Optional[Antichain] = None,
        results: Optional[Sequence[Result]] = None,
    ) -> bool:
        return self.seal(
            output, bound, pending=pending, results=results
        ).sealed

    def __repr__(self) -> str:
        return (
            f"ProgressTracker(bounds={self._bounds!r}, "
            f"operators={self.operators!r}, "
            f"messages={len(self._messages)}, outputs={self.outputs!r})"
        )
