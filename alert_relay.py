"""Minimum-time alert relay scheduling (值班演练告警转告调度).

Model
-----
* An alert is known by ``source`` at minute 0.
* A phone call uses one contact edge, occupies *both* parties for its whole
  duration, and may be initiated by either side.  When the call completes,
  an uninformed participant learns the message and may relay it onwards.
  Calls between two already-informed people are useless and never scheduled.
* Each person may take part in at most one call at a time.
* Each person may have do-not-disturb (DND) intervals ``[start, end)`` during
  which they cannot be on a call.  A call ``[t, t+d)`` must not overlap any
  DND interval of either party (touching a boundary is allowed).
* A *post* (岗位) is a named group of people with a quorum ``required``:
  the post is confirmed once ``required`` distinct members know the message.
  ``required == 1`` models "同岗允许由一人代收"; ``required == 2`` models
  "两处独立站点都确认".
* All times are integer minutes.  An optional ``deadline`` bounds the window.

The solver searches (Dijkstra over information-set / pending / busy-vector
states, advancing between event times) for a schedule that minimises the
makespan, i.e. the earliest time by which every post is confirmed.  Because
it explores all call matchings rather than committing greedily, it avoids
the "dial the nearest first" trap where a short call ties up the only
colleague able to reach another post.  If full confirmation is impossible,
or only possible after the deadline, it reports the maximum set of posts
that can still be confirmed within the deadline window, together with a
witness schedule.

Public API: ``Person``, ``Post``, ``Problem``, ``Call``, ``Result``, ``solve``.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field

__all__ = ["Person", "Post", "Problem", "Call", "Result", "solve"]

_INF = float("inf")


@dataclass(frozen=True)
class Person:
    """A team member. ``dnd`` is a tuple of ``(start, end)`` busy intervals."""

    name: str
    dnd: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Post:
    """A duty post confirmed once ``required`` distinct members are informed."""

    name: str
    members: tuple[int, ...]
    required: int = 1


@dataclass(frozen=True)
class Call:
    """One scheduled call: ``caller`` (informed side) phones ``callee``."""

    caller: int
    callee: int
    start: int
    end: int


@dataclass
class Problem:
    """Problem instance.

    people:   list of :class:`Person` (1..10 people).
    edges:    undirected contacts as ``(i, j, minutes)`` triples.
    posts:    list of :class:`Post` to confirm.
    source:   index of the person who receives the initial alert at minute 0.
    deadline: optional integer minute; confirmations must happen at times
              ``<= deadline`` to count as inside the window.
    """

    people: list[Person]
    edges: list[tuple[int, int, int]]
    posts: list[Post]
    source: int = 0
    deadline: int | None = None


@dataclass
class Result:
    """Solver output.

    status:   "ok"                -- every post confirmed, on time;
              "deadline_exceeded" -- all posts confirmable, but the earliest
                                     full schedule finishes after the deadline;
              "infeasible"        -- some post can never be confirmed at all.
    makespan: earliest minute by which all posts are confirmed (None if
              infeasible).
    calls / post_times: the schedule behind ``makespan`` (for "infeasible"
              this is the best-coverage schedule instead).
    covered_posts / uncovered_posts: posts that can / cannot be confirmed
              within the deadline window (or overall when no deadline is set).
    coverage_calls / coverage_post_times: a witness schedule achieving the
              reported coverage.
    """

    status: str
    makespan: int | None
    calls: list[Call]
    post_times: dict[str, int | None]
    covered_posts: list[str]
    uncovered_posts: list[str]
    coverage_calls: list[Call]
    coverage_post_times: dict[str, int | None]
    deadline: int | None = None


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _normalize(problem: Problem):
    people = list(problem.people)
    if not (1 <= len(people) <= 10):
        raise ValueError("people count must be between 1 and 10")
    n = len(people)
    for p in people:
        if not isinstance(p.name, str) or not p.name:
            raise ValueError("every person needs a non-empty name")
        for iv in p.dnd:
            if len(iv) != 2:
                raise ValueError(f"bad dnd interval {iv!r} for {p.name!r}")
            s, e = iv
            if not (_is_int(s) and _is_int(e)) or not (0 <= s < e):
                raise ValueError(f"bad dnd interval {iv!r} for {p.name!r}")
    if not (_is_int(problem.source) and 0 <= problem.source < n):
        raise ValueError("source index out of range")

    best: dict[tuple[int, int], int] = {}
    for edge in problem.edges:
        if len(edge) != 3:
            raise ValueError(f"bad edge {edge!r}")
        i, j, d = edge
        if not (_is_int(i) and _is_int(j) and _is_int(d)):
            raise ValueError(f"bad edge {edge!r}")
        if i == j or not (0 <= i < n) or not (0 <= j < n):
            raise ValueError(f"edge endpoint out of range: {edge!r}")
        if d <= 0:
            raise ValueError(f"edge duration must be positive: {edge!r}")
        key = (min(i, j), max(i, j))
        best[key] = min(d, best.get(key, d))
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for (i, j), d in sorted(best.items()):
        adj[i].append((j, d))
        adj[j].append((i, d))

    posts = list(problem.posts)
    for p in posts:
        if not isinstance(p.name, str) or not p.name:
            raise ValueError("every post needs a non-empty name")
        if not p.members:
            raise ValueError(f"post {p.name!r} has no members")
        for m in p.members:
            if not (_is_int(m) and 0 <= m < n):
                raise ValueError(f"post {p.name!r} member index out of range")
        if not _is_int(p.required) or p.required < 1:
            raise ValueError(f"post {p.name!r} has bad required count")
        if p.required > len(set(p.members)):
            raise ValueError(
                f"post {p.name!r} requires {p.required} distinct sites but "
                f"has only {len(set(p.members))} distinct members"
            )

    deadline = problem.deadline
    if deadline is not None and (not _is_int(deadline) or deadline < 0):
        raise ValueError("deadline must be a non-negative integer or None")

    dnd = [tuple((int(s), int(e)) for s, e in p.dnd) for p in people]
    return people, adj, dnd, posts, problem.source, deadline


def _matchings(cand):
    """All non-empty matchings (sets of vertex-disjoint calls) of ``cand``."""
    out: list[tuple] = []

    def rec(i: int, used: int, chosen: list) -> None:
        if i == len(cand):
            if chosen:
                out.append(tuple(chosen))
            return
        rec(i + 1, used, chosen)
        u, v, d = cand[i]
        if not (used >> u) & 1 and not (used >> v) & 1:
            chosen.append((u, v, d))
            rec(i + 1, used | (1 << u) | (1 << v), chosen)
            chosen.pop()

    rec(0, 0, [])
    return out


def solve(problem: Problem, node_limit: int = 300_000) -> Result:
    """Find the earliest all-posts-confirmed call schedule.

    Returns a :class:`Result`.  Raises ``ValueError`` for malformed input and
    ``RuntimeError`` if the internal search node limit is exceeded.
    """
    people, adj, dnd, posts, source, deadline = _normalize(problem)
    n = len(people)

    def available(i: int, t: int, d: int) -> bool:
        for s, e in dnd[i]:
            if t < e and s < t + d:
                return False
        return True

    member_sets = [tuple(sorted(set(p.members))) for p in posts]
    required = [p.required for p in posts]
    full_posts = (1 << len(posts)) - 1

    def confirmed_posts(mask: int) -> int:
        cm = 0
        for pi, (ms, req) in enumerate(zip(member_sets, required)):
            if sum((mask >> m) & 1 for m in ms) >= req:
                cm |= 1 << pi
        return cm

    dnd_ends = [sorted({e for _, e in dnd[i]}) for i in range(n)]

    def next_event(t: int, busy: tuple[int, ...]):
        nxt = None
        for b in busy:
            if b > t and (nxt is None or b < nxt):
                nxt = b
        for ends in dnd_ends:
            for e in ends:
                if e > t:
                    if nxt is None or e < nxt:
                        nxt = e
                    break
        return nxt

    # State: (informed_mask, pending_mask, busy) where busy[i] is the minute
    # person i becomes free (<= current time means free) and pending people
    # become informed when their current call completes (at busy[i]).
    start_state = (1 << source, 0, (0,) * n)
    dist = {start_state: 0}
    parent: dict = {}
    counter = itertools.count()
    pq = [(0, next(counter), start_state)]
    goal = None  # (state, t)
    best_cover = (-1, 0, None)  # (count, posts_bitmask, state)
    expansions = 0

    def push(t, mask, pending, busy, prev_state, calls):
        t2 = next_event(t, busy)
        if t2 is None:
            return
        for i in range(n):
            if (pending >> i) & 1 and busy[i] <= t2:
                mask |= 1 << i
                pending &= ~(1 << i)
        nb = tuple(b if b > t2 else t2 for b in busy)
        state2 = (mask, pending, nb)
        if t2 < dist.get(state2, _INF):
            dist[state2] = t2
            parent[state2] = (
                prev_state,
                tuple(Call(u, v, t, t + d) for (u, v, d) in calls),
            )
            heapq.heappush(pq, (t2, next(counter), state2))

    while pq:
        t, _, state = heapq.heappop(pq)
        if t != dist.get(state):
            continue
        mask, pending, busy = state
        expansions += 1
        if expansions > node_limit:
            raise RuntimeError(f"search node limit ({node_limit}) exceeded")

        cm = confirmed_posts(mask)
        cnt = bin(cm).count("1")
        if deadline is None or t <= deadline:
            if cnt > best_cover[0]:
                best_cover = (cnt, cm, state)
        if cm == full_posts:
            goal = (state, t)
            break

        free = [i for i in range(n) if busy[i] <= t]
        informed_free = [i for i in free if (mask >> i) & 1]
        uninformed_free = {
            i for i in free if not ((mask | pending) >> i) & 1
        }
        cand = []
        for u in informed_free:
            for v, d in adj[u]:
                if (
                    v in uninformed_free
                    and available(u, t, d)
                    and available(v, t, d)
                ):
                    cand.append((u, v, d))
        for matching in _matchings(cand):
            nb = list(busy)
            np_ = pending
            for u, v, d in matching:
                nb[u] = nb[v] = t + d
                np_ |= 1 << v
            push(t, mask, np_, tuple(nb), state, matching)
        # Pure wait: advance to the next event without starting calls.
        push(t, mask, pending, busy, state, ())

    def build_calls(state) -> list[Call]:
        calls: list[Call] = []
        while state in parent:
            prev, cs = parent[state]
            calls.extend(cs)
            state = prev
        calls.reverse()
        return calls

    def post_times_from_calls(calls) -> dict[str, int | None]:
        inform: list[int | None] = [None] * n
        inform[source] = 0
        for c in calls:
            inform[c.callee] = c.end
        out: dict[str, int | None] = {}
        for p, ms, req in zip(posts, member_sets, required):
            times = sorted(x for x in (inform[m] for m in ms) if x is not None)
            out[p.name] = times[req - 1] if len(times) >= req else None
        return out

    bc_cnt, bc_mask, bc_state = best_cover
    covered = [p.name for i, p in enumerate(posts) if (bc_mask >> i) & 1]
    uncovered = [p.name for i, p in enumerate(posts) if not (bc_mask >> i) & 1]
    cov_calls = build_calls(bc_state) if bc_state is not None else []
    cov_pt = post_times_from_calls(cov_calls)

    if goal is not None:
        gstate, gt = goal
        calls = build_calls(gstate)
        pt = post_times_from_calls(calls)
        makespan = max((x for x in pt.values() if x is not None), default=0)
        status = "ok" if (deadline is None or gt <= deadline) else "deadline_exceeded"
        return Result(
            status=status,
            makespan=makespan,
            calls=calls,
            post_times=pt,
            covered_posts=covered,
            uncovered_posts=uncovered,
            coverage_calls=cov_calls,
            coverage_post_times=cov_pt,
            deadline=deadline,
        )

    return Result(
        status="infeasible",
        makespan=None,
        calls=cov_calls,
        post_times=cov_pt,
        covered_posts=covered,
        uncovered_posts=uncovered,
        coverage_calls=cov_calls,
        coverage_post_times=cov_pt,
        deadline=deadline,
    )
