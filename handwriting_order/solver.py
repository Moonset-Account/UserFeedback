"""Exact search for the cheapest feasible explanation.

The search enumerates three kinds of choice:

1. the pen direction of every stroke that carries two or more crossings
   (a stroke with zero or one crossing has direction-independent events);
2. the order of the strokes belonging to each writer (strokes of one writer
   never overlap in time, so they form a sequence);
3. for every crossing, whether the observed ink layer is *honoured* (the
   observed upper stroke passed second) or *set aside* (暂缓采信, paying
   ``defer_cost``; the reverse order is adopted).

Choices (1) and (2) define a mandatory precedence graph; option (3) adds,
per crossing, either the claim edge or its reverse.  The search keeps the
graph acyclic and minimises the total cost of the reversed claims.

The result is a partial order for one cheapest explanation.  Any total order
extending that partial order is a timeline with the same cost, which is what
lets :func:`optimal_precedence` answer "do all cheapest explanations agree?".
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .model import Crossing, EventOrder, Mark, Problem, Stroke

DEFAULT_SEARCH_LIMIT = 2_000_000


class SolutionError(Exception):
    """Base class for solver failures."""


class InfeasibleProblem(SolutionError):
    """No timeline satisfies the mandatory pen-up/pen-down constraints."""


class SearchLimitExceeded(SolutionError):
    """The exhaustive search would exceed the configured node limit."""


def down_event(stroke: str) -> tuple:
    return ("down", stroke)


def up_event(stroke: str) -> tuple:
    return ("up", stroke)


def pass_event(stroke: str, crossing: str) -> tuple:
    return ("pass", stroke, crossing)


def _event_key(event: tuple) -> tuple:
    # Event tuples are already comparable, but normalise so mixed arity
    # sorts cleanly even if a stroke id is numeric-looking.
    return (event[0],) + tuple(str(part) for part in event[1:])


def event_of_mark(mark: Mark) -> tuple:
    if mark.kind == "pass":
        return pass_event(mark.stroke, mark.crossing)
    return (mark.kind, mark.stroke)


class _Graph:
    """Small mutable directed graph with incremental cycle checking."""

    __slots__ = ("succ", "pred")

    def __init__(self) -> None:
        self.succ: dict[tuple, set[tuple]] = {}
        self.pred: dict[tuple, set[tuple]] = {}

    def add_node(self, node: tuple) -> None:
        self.succ.setdefault(node, set())
        self.pred.setdefault(node, set())

    def reachable(self, start: tuple, target: tuple) -> bool:
        if start == target:
            return True
        seen = {start}
        stack = [start]
        while stack:
            node = stack.pop()
            for nxt in self.succ.get(node, ()):
                if nxt == target:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return False

    def add_edge(self, source: tuple, target: tuple) -> tuple[bool, bool]:
        """Add source -> target.

        Returns ``(ok, added)``.  ``ok`` is False when the edge would create
        a cycle; ``added`` says whether the graph actually changed (an
        already-present edge is fine and needs no rollback).
        """
        if source == target:
            return False, False
        self.add_node(source)
        self.add_node(target)
        if target in self.succ[source]:
            return True, False
        if self.reachable(target, source):
            return False, False
        self.succ[source].add(target)
        self.pred[target].add(source)
        return True, True

    def remove_edge(self, source: tuple, target: tuple) -> None:
        self.succ[source].discard(target)
        self.pred[target].discard(source)


class _Cycle(Exception):
    pass


def _stroke_chain(stroke: Stroke, direction: int) -> list[tuple]:
    crossing_ids = list(stroke.crossings)
    if direction:
        crossing_ids.reverse()
    chain = [down_event(stroke.id)]
    chain.extend(pass_event(stroke.id, cid) for cid in crossing_ids)
    chain.append(up_event(stroke.id))
    return chain


def _writer_stroke_lists(problem: Problem) -> tuple[list[str], dict[str, list[str]]]:
    writers: list[str] = []
    groups: dict[str, list[str]] = {}
    for stroke in problem.strokes:
        if stroke.writer not in groups:
            groups[stroke.writer] = []
            writers.append(stroke.writer)
        groups[stroke.writer].append(stroke.id)
    return writers, groups


def _directionable_strokes(problem: Problem) -> list[str]:
    return [s.id for s in problem.strokes if len(s.crossings) >= 2]


@dataclass
class CrossingVerdict:
    crossing: str
    observed_upper: str
    other_stroke: str
    trusted: bool
    defer_cost_paid: int
    upper_pass_position: int
    other_pass_position: int

    @property
    def upper_pass_earlier(self) -> bool:
        return self.upper_pass_position < self.other_pass_position

    @property
    def consistent_with_observation(self) -> bool:
        """Whether this timeline's actual pass order matches the ink layer."""
        if self.trusted:
            return True
        # Observation: upper on top => upper passed second => upper later.
        return not self.upper_pass_earlier


@dataclass
class Solution:
    total_cost: int
    timeline: tuple[tuple, ...]
    deferred: tuple[str, ...]
    verdicts: Mapping[str, CrossingVerdict]
    direction_choices: Mapping[str, int]
    writer_orders: Mapping[str, tuple[str, ...]]
    search_nodes: int

    def position(self, event: tuple) -> int:
        return self.timeline.index(event)

    def crossing_review(self) -> list[str]:
        lines = []
        for cid in sorted(self.verdicts):
            v = self.verdicts[cid]
            if v.trusted:
                state = "trusted"
            else:
                state = f"set aside (cost {v.defer_cost_paid})"
            actual = (
                "upper passes first"
                if v.upper_pass_earlier
                else "upper passes second"
            )
            lines.append(
                f"{cid}: observed upper={v.observed_upper}; "
                f"{v.observed_upper} pass at t{v.upper_pass_position}, "
                f"{v.other_stroke} pass at t{v.other_pass_position} "
                f"({actual}); {state}"
            )
        return lines


class _Search:
    def __init__(self, problem: Problem, pair: tuple[tuple, tuple] | None,
                 limit: int) -> None:
        self.problem = problem
        self.pair = pair
        self.limit = limit
        self.nodes = 0
        self.best: int | None = None
        self.rep_edges: list[tuple] = []
        self.rep_violated: frozenset[str] = frozenset()
        self.rep_directions: dict[str, int] = {}
        self.rep_writer_orders: dict[str, tuple[str, ...]] = {}
        self.can_ab = False
        self.can_ba = False
        self._current_directions: dict[str, int] = {}
        self._current_writer_orders: dict[str, tuple[str, ...]] = {}

    # -- crossing orientation search -------------------------------------
    def _recurse(self, graph: _Graph, edges: list[tuple],
                 crossings: Sequence[Crossing], index: int, cost: int,
                 violated: frozenset[str]) -> None:
        self.nodes += 1
        if self.nodes > self.limit:
            raise SearchLimitExceeded(
                f"search exceeded {self.limit} nodes; reduce the instance "
                "or raise the limit explicitly"
            )
        if self.best is not None:
            if self.pair is None:
                # Only one cheapest explanation is needed: any equal-cost
                # sibling would not change the reported cost or timeline shape.
                if cost >= self.best:
                    return
            elif cost > self.best:
                return
            elif (self.can_ab and self.can_ba):
                # Every cheapest explanation already seen agrees there is
                # no forced order; no further explanation can remove that.
                return
        if index == len(crossings):
            self._record(graph, edges, cost, violated)
            return

        crossing = crossings[index]
        upper = crossing.observed_upper
        lower = (
            crossing.stroke_a
            if crossing.stroke_b == upper
            else crossing.stroke_b
        )

        # Option 1: trust the observed layer -- the upper stroke, being on
        # top, passed second, so lower must pass before upper.
        claim = (pass_event(lower, crossing.id), pass_event(upper, crossing.id))
        ok, added = graph.add_edge(*claim)
        if ok:
            if added:
                edges.append(claim)
            self._recurse(graph, edges, crossings, index + 1, cost, violated)
            if added:
                edges.pop()
                graph.remove_edge(*claim)

        # Option 2: set the observation aside (暂缓采信) and pay its cost.
        # Suspending trust means the crossing imposes no ordering of its own;
        # its two passes are ordered only by whatever else the timeline forces.
        # This is essential: a deferred crossing may end up compatible with
        # *both* orders, which is exactly the "both orders explainable" case.
        self._recurse(
            graph, edges, crossings, index + 1,
            cost + crossing.defer_cost, violated | {crossing.id},
        )

    def _record(self, graph: _Graph, edges: list[tuple], cost: int,
                violated: frozenset[str]) -> None:
        if self.pair is not None:
            mark_a, mark_b = self.pair
            before = graph.reachable(mark_a, mark_b)
            after = graph.reachable(mark_b, mark_a)
            can_ab = not after
            can_ba = not before
        else:
            can_ab = can_ba = False

        if self.best is None or cost < self.best:
            self.best = cost
            self.rep_edges = list(edges)
            self.rep_violated = violated
            self.rep_directions = dict(self._current_directions)
            self.rep_writer_orders = {
                w: tuple(o) for w, o in self._current_writer_orders.items()
            }
            self.can_ab = can_ab
            self.can_ba = can_ba
        elif cost == self.best:
            self.can_ab = self.can_ab or can_ab
            self.can_ba = self.can_ba or can_ba

    # -- driver -----------------------------------------------------------
    def run(self) -> "_Search":
        writers, groups = _writer_stroke_lists(self.problem)
        directionable = _directionable_strokes(self.problem)
        fixed_edges = self._fixed_edges()

        for bits in itertools.product((0, 1), repeat=len(directionable)):
            direction = dict(zip(directionable, bits))
            direction_edges: list[tuple] = []
            try:
                graph = _Graph()
                for source, target in fixed_edges:
                    self._must_add(graph, direction_edges, source, target)
                for stroke in self.problem.strokes:
                    chain = _stroke_chain(stroke, direction.get(stroke.id, 0))
                    for source, target in zip(chain, chain[1:]):
                        self._must_add(graph, direction_edges, source, target)
            except _Cycle:
                continue
            self._current_directions = direction
            self._current_writer_orders = {}
            self._grow_writers(graph, direction_edges, writers, groups, 0)
        if self.best is None:
            raise InfeasibleProblem(
                "no timeline satisfies the mandatory known pen-up/pen-down "
                "order and one-stroke-per-writer-at-a-time constraints"
            )
        return self

    def _fixed_edges(self) -> list[tuple]:
        edges: list[tuple] = []
        for order in self.problem.known_orders:
            edges.append(
                (
                    (order.before_event, order.before_stroke),
                    (order.after_event, order.after_stroke),
                )
            )
        return edges

    @staticmethod
    def _must_add(graph: _Graph, edges: list[tuple], source: tuple,
                  target: tuple) -> None:
        ok, added = graph.add_edge(source, target)
        if not ok:
            raise _Cycle
        if added:
            edges.append((source, target))

    def _grow_writers(self, graph: _Graph, edges: list[tuple],
                      writers: list[str], groups: dict[str, list[str]],
                      writer_index: int) -> None:
        if writer_index == len(writers):
            self._run_crossings(graph, edges)
            return
        writer = writers[writer_index]
        ids = groups[writer]
        remaining = list(ids)
        self._place_writer(graph, edges, writers, groups, writer_index,
                           writer, remaining, ())

    def _place_writer(self, graph: _Graph, edges: list[tuple],
                      writers: list[str], groups: dict[str, list[str]],
                      writer_index: int, writer: str, remaining: list[str],
                      placed: tuple[str, ...]) -> None:
        if not remaining:
            self._current_writer_orders[writer] = placed
            self._grow_writers(graph, edges, writers, groups, writer_index + 1)
            del self._current_writer_orders[writer]
            return
        if placed:
            previous = placed[-1]
        else:
            previous = None
        for position, candidate in enumerate(remaining):
            removed: tuple | None = None
            ok = True
            if previous is not None:
                edge = (up_event(previous), down_event(candidate))
                pre_existing = edge[1] in graph.succ.get(edge[0], ())
                try:
                    self._must_add(graph, edges, *edge)
                except _Cycle:
                    ok = False
                if ok and not pre_existing:
                    removed = edge
            if ok:
                rest = remaining[:position] + remaining[position + 1:]
                self._place_writer(
                    graph, edges, writers, groups, writer_index, writer,
                    rest, placed + (candidate,),
                )
            if removed is not None:
                edges.pop()
                graph.remove_edge(*removed)

    # -- crossing orientation search -------------------------------------
    def _run_crossings(self, graph: _Graph, edges: list[tuple]) -> None:
        crossings = self.problem.crossings
        self._recurse(graph, edges, crossings, 0, 0, frozenset())


def _timeline_from_edges(edges: Iterable[tuple]) -> tuple[tuple, ...]:
    graph = _Graph()
    for source, target in edges:
        ok, _ = graph.add_edge(source, target)
        if not ok:
            raise InfeasibleProblem("internal error: representative graph cyclic")

    indegree = {node: len(graph.pred[node]) for node in graph.succ}
    heap = [( _event_key(node), node) for node, deg in indegree.items() if deg == 0]
    heapq.heapify(heap)
    timeline: list[tuple] = []
    while heap:
        _, node = heapq.heappop(heap)
        timeline.append(node)
        for nxt in graph.succ[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, (_event_key(nxt), nxt))
    if len(timeline) != len(indegree):
        raise InfeasibleProblem("internal error: representative graph cyclic")
    return tuple(timeline)


def _verdicts(problem: Problem, timeline: tuple[tuple, ...],
              violated: frozenset[str]) -> dict[str, CrossingVerdict]:
    positions = {event: index for index, event in enumerate(timeline)}
    verdicts: dict[str, CrossingVerdict] = {}
    for crossing in problem.crossings:
        upper = crossing.observed_upper
        other = (
            crossing.stroke_a
            if crossing.stroke_b == upper
            else crossing.stroke_b
        )
        upper_event = pass_event(upper, crossing.id)
        other_event = pass_event(other, crossing.id)
        trusted = crossing.id not in violated
        verdicts[crossing.id] = CrossingVerdict(
            crossing=crossing.id,
            observed_upper=upper,
            other_stroke=other,
            trusted=trusted,
            defer_cost_paid=0 if trusted else crossing.defer_cost,
            upper_pass_position=positions[upper_event],
            other_pass_position=positions[other_event],
        )
    return verdicts


def analyze(problem: Problem,
            search_limit: int = DEFAULT_SEARCH_LIMIT) -> Solution:
    """Return one cheapest feasible explanation and its review timeline."""
    problem.validate()
    search = _Search(problem, None, search_limit).run()
    timeline = _timeline_from_edges(search.rep_edges)
    verdicts = _verdicts(problem, timeline, search.rep_violated)
    deferred = tuple(
        c.id for c in problem.crossings if c.id in search.rep_violated
    )
    return Solution(
        total_cost=search.best or 0,
        timeline=timeline,
        deferred=deferred,
        verdicts=verdicts,
        direction_choices=dict(search.rep_directions),
        writer_orders=dict(search.rep_writer_orders),
        search_nodes=search.nodes,
    )


def _validate_mark(problem: Problem, mark: Mark) -> tuple:
    by_id = problem.stroke_index()
    if mark.stroke not in by_id:
        raise ValueError(f"mark refers to unknown stroke {mark.stroke!r}")
    if mark.kind == "pass":
        stroke = by_id[mark.stroke]
        if mark.crossing not in stroke.crossings:
            raise ValueError(
                f"stroke {mark.stroke!r} does not carry crossing "
                f"{mark.crossing!r}"
            )
    return event_of_mark(mark)


def optimal_precedence(problem: Problem, mark_a: Mark, mark_b: Mark,
                       search_limit: int = DEFAULT_SEARCH_LIMIT) -> "PrecedenceResult":
    """Decide the relative time order of two marks over *all* cheapest explanations."""
    problem.validate()
    event_a = _validate_mark(problem, mark_a)
    event_b = _validate_mark(problem, mark_b)
    if event_a == event_b:
        raise ValueError("mark_a and mark_b must be two different events")
    search = _Search(problem, (event_a, event_b), search_limit).run()
    return PrecedenceResult(
        mark_a=mark_a,
        mark_b=mark_b,
        min_cost=search.best or 0,
        a_before_b=search.can_ab,
        b_before_a=search.can_ba,
    )


@dataclass(frozen=True)
class PrecedenceResult:
    mark_a: Mark
    mark_b: Mark
    min_cost: int
    a_before_b: bool
    b_before_a: bool

    @property
    def relation(self) -> str:
        """One of ``"a_before_b"``, ``"b_before_a"`` or ``"both"``."""
        if self.a_before_b and not self.b_before_a:
            return "a_before_b"
        if self.b_before_a and not self.a_before_b:
            return "b_before_a"
        return "both"

    @property
    def all_agree(self) -> bool:
        return self.relation != "both"
