"""Tests for alert_relay, using only locally generated synthetic data."""

import heapq
import itertools
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from alert_relay import Call, Person, Post, Problem, solve


# ---------------------------------------------------------------------------
# Independent helpers used to check the solver from the outside.
# ---------------------------------------------------------------------------

def simulate(problem, calls):
    """Independently validate a schedule and derive per-post confirm times.

    Checks: contact exists with matching duration, both parties free,
    DND respected, caller informed before the call starts, callee newly
    informed at call end.  Returns {post_name: time or None}.
    """
    n = len(problem.people)
    dur = {}
    for i, j, d in problem.edges:
        key = frozenset((i, j))
        dur[key] = min(d, dur.get(key, d))
    inform = [None] * n
    inform[problem.source] = 0
    free_at = [0] * n
    for c in sorted(calls, key=lambda c: (c.start, c.caller, c.callee)):
        assert isinstance(c, Call)
        key = frozenset((c.caller, c.callee))
        assert key in dur, f"no contact for call {c}"
        assert c.end - c.start == dur[key], f"duration mismatch for {c}"
        assert c.start >= free_at[c.caller], f"caller busy during {c}"
        assert c.start >= free_at[c.callee], f"callee busy during {c}"
        assert inform[c.caller] is not None and inform[c.caller] <= c.start, (
            f"caller not informed in time for {c}"
        )
        assert inform[c.callee] is None, f"callee already informed before {c}"
        for p in (c.caller, c.callee):
            for s, e in problem.people[p].dnd:
                assert c.end <= s or c.start >= e, f"call {c} violates dnd"
        free_at[c.caller] = free_at[c.callee] = c.end
        inform[c.callee] = c.end
    times = {}
    for post in problem.posts:
        got = sorted(inform[m] for m in set(post.members) if inform[m] is not None)
        times[post.name] = (
            got[post.required - 1] if len(got) >= post.required else None
        )
    return times


def greedy_nearest_first(problem):
    """Baseline: whenever possible, an informed free person immediately
    starts the shortest available call to an uninformed person
    (ties broken by callee/caller index).  Returns the makespan."""
    n = len(problem.people)
    dur = {}
    for i, j, d in problem.edges:
        key = frozenset((i, j))
        dur[key] = min(d, dur.get(key, d))
    adj = [[] for _ in range(n)]
    for key, d in dur.items():
        i, j = sorted(key)
        adj[i].append((j, d))
        adj[j].append((i, d))

    def avail(p, t, d):
        return all(t + d <= s or t >= e for s, e in problem.people[p].dnd)

    informed = {problem.source}
    free_at = [0] * n
    inform_t = [None] * n
    inform_t[problem.source] = 0
    pending = []  # (time, person)
    t = 0
    for _ in range(100000):
        still = []
        for pt, p in pending:
            if pt <= t:
                if p not in informed:
                    informed.add(p)
                    inform_t[p] = pt
            else:
                still.append((pt, p))
        pending = still
        if len(informed) == n:
            return max(x for x in inform_t if x is not None)
        best = None
        for u in sorted(informed):
            if free_at[u] > t:
                continue
            for v, d in adj[u]:
                if v in informed or any(p == v for _, p in pending):
                    continue
                if free_at[v] > t:
                    continue
                if not (avail(u, t, d) and avail(v, t, d)):
                    continue
                cand = (d, v, u)
                if best is None or cand < best:
                    best = cand
        if best is None:
            nxt = [b for b in free_at if b > t]
            nxt += [e for p in problem.people for _, e in p.dnd if e > t]
            if not nxt:
                return None
            t = min(nxt)
            continue
        d, v, u = best
        free_at[u] = free_at[v] = t + d
        pending.append((t + d, v))
    raise AssertionError("greedy did not terminate")


def brute_force(problem, horizon):
    """Independent minute-stepping exhaustive search (allows call starts at
    every integer minute).  Returns (makespan or None, best coverage count
    within the deadline window)."""
    n = len(problem.people)
    dur = {}
    for i, j, d in problem.edges:
        key = frozenset((i, j))
        dur[key] = min(d, dur.get(key, d))
    adj = [[] for _ in range(n)]
    for key, d in dur.items():
        i, j = sorted(key)
        adj[i].append((j, d))
        adj[j].append((i, d))

    def avail(p, t, d):
        return all(t + d <= s or t >= e for s, e in problem.people[p].dnd)

    posts = problem.posts

    def confirmed_count(mask):
        c = 0
        for post in posts:
            if sum((mask >> m) & 1 for m in set(post.members)) >= post.required:
                c += 1
        return c

    def all_matchings(cand):
        out = []

        def rec(i, used, chosen):
            if i == len(cand):
                out.append(chosen)
                return
            rec(i + 1, used, chosen)
            u, v, d = cand[i]
            if not (used >> u) & 1 and not (used >> v) & 1:
                rec(i + 1, used | (1 << u) | (1 << v), chosen + ((u, v, d),))

        rec(0, 0, ())
        return out

    total = len(posts)
    deadline = problem.deadline
    # Time-expanded Dijkstra: the current minute is part of the state key, so
    # no domination assumption is made.  busy[i] is 0 when person i is free.
    start = (1 << problem.source, 0, (0,) * n)
    seen = {(0, start)}
    ctr = itertools.count(1)
    pq = [(0, 0, start)]
    best_cover = 0
    makespan = None
    while pq:
        t, _, st = heapq.heappop(pq)
        mask, pending, busy = st
        if deadline is None or t <= deadline:
            best_cover = max(best_cover, confirmed_count(mask))
        if confirmed_count(mask) == total:
            makespan = t
            break
        if t >= horizon:
            continue
        cand = []
        for u in range(n):
            if busy[u] or not (mask >> u) & 1:
                continue
            for v, d in adj[u]:
                if busy[v] or ((mask | pending) >> v) & 1:
                    continue
                if avail(u, t, d) and avail(v, t, d):
                    cand.append((u, v, d))
        for matching in all_matchings(cand):  # includes the empty matching
            nb = list(busy)
            npd = pending
            for u, v, d in matching:
                nb[u] = nb[v] = t + d
                npd |= 1 << v
            t2 = t + 1
            m2 = mask
            for i in range(n):
                if (npd >> i) & 1 and nb[i] <= t2:
                    m2 |= 1 << i
                    npd &= ~(1 << i)
            st2 = (m2, npd, tuple(b if b > t2 else 0 for b in nb))
            key = (t2, st2)
            if key not in seen:
                seen.add(key)
                heapq.heappush(pq, (t2, next(ctr), st2))
    return makespan, best_cover


def trap_problem(deadline=None):
    """S(0) is alerted.  B(1) is a near contact, C(2) the only colleague who
    can reach the night-shift D(3).  Dialling the nearest first ties up the
    line and finishes later than calling C first."""
    people = [Person("S"), Person("B"), Person("C"), Person("D")]
    edges = [(0, 1, 1), (0, 2, 1), (2, 3, 10)]
    posts = [Post("post-B", (1,)), Post("post-C", (2,)), Post("post-D", (3,))]
    return Problem(people, edges, posts, source=0, deadline=deadline)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBasic(unittest.TestCase):
    def test_single_person_no_calls(self):
        prob = Problem([Person("solo")], [], [Post("desk", (0,))], source=0)
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 0)
        self.assertEqual(res.calls, [])
        self.assertEqual(res.post_times, {"desk": 0})
        self.assertEqual(res.uncovered_posts, [])

    def test_simple_chain(self):
        people = [Person("S"), Person("A"), Person("B")]
        prob = Problem(
            people,
            [(0, 1, 2), (1, 2, 3)],
            [Post("pa", (1,)), Post("pb", (2,))],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 5)
        self.assertEqual(res.post_times, {"pa": 2, "pb": 5})
        self.assertEqual(simulate(prob, res.calls), res.post_times)
        self.assertEqual(len(res.calls), 2)

    def test_parallel_calls(self):
        # S->A (0-2), then S->B and A->C run in parallel (2-4).
        people = [Person("S"), Person("A"), Person("B"), Person("C")]
        prob = Problem(
            people,
            [(0, 1, 2), (0, 2, 2), (1, 3, 2)],
            [Post("pa", (1,)), Post("pb", (2,)), Post("pc", (3,))],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 4)
        self.assertEqual(simulate(prob, res.calls), res.post_times)
        starts = sorted(c.start for c in res.calls)
        self.assertEqual(starts, [0, 2, 2])  # two calls overlap at minute 2

    def test_no_double_booking(self):
        # S cannot phone A and B at the same time.
        people = [Person("S"), Person("A"), Person("B")]
        prob = Problem(
            people,
            [(0, 1, 5), (0, 2, 5)],
            [Post("pa", (1,)), Post("pb", (2,))],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.makespan, 10)
        self.assertEqual(simulate(prob, res.calls), res.post_times)


class TestGreedyTrap(unittest.TestCase):
    def test_solver_beats_nearest_first_greedy(self):
        prob = trap_problem()
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        # Optimal: S->C (0-1), C->D (1-11), S->B (1-2)  => 11.
        self.assertEqual(res.makespan, 11)
        self.assertEqual(res.post_times, {"post-B": 2, "post-C": 1, "post-D": 11})
        self.assertEqual(simulate(prob, res.calls), res.post_times)
        # The naive nearest-first baseline is strictly slower.
        self.assertEqual(greedy_nearest_first(prob), 12)
        # The night-shift call must start at minute 1 in the optimal plan.
        night = [c for c in res.calls if c.callee == 3]
        self.assertEqual(len(night), 1)
        self.assertEqual((night[0].caller, night[0].start), (2, 1))


class TestDnd(unittest.TestCase):
    def test_dnd_forces_wait(self):
        people = [Person("S"), Person("A", dnd=((0, 5),))]
        prob = Problem(people, [(0, 1, 3)], [Post("pa", (1,))], source=0)
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 8)  # call runs 5-8
        self.assertEqual(simulate(prob, res.calls), res.post_times)

    def test_dnd_boundary_touch_allowed(self):
        # Call ending exactly when DND starts is fine.
        people = [Person("S"), Person("A", dnd=((2, 5),))]
        prob = Problem(people, [(0, 1, 2)], [Post("pa", (1,))], source=0)
        res = solve(prob)
        self.assertEqual(res.makespan, 2)
        # Call starting exactly when DND ends is fine.
        people2 = [Person("S"), Person("A", dnd=((2, 5),))]
        prob2 = Problem(people2, [(0, 1, 3)], [Post("pa", (1,))], source=0)
        res2 = solve(prob2)
        self.assertEqual(res2.makespan, 8)  # 0-3 blocked, runs 5-8

    def test_source_dnd(self):
        people = [Person("S", dnd=((0, 2),)), Person("A")]
        prob = Problem(people, [(0, 1, 1)], [Post("pa", (1,))], source=0)
        res = solve(prob)
        self.assertEqual(res.makespan, 3)

    def test_dnd_choice_between_windows(self):
        # A is busy 3-10; the 4-minute call fits before (cannot: 0-4 overlaps)
        # so it must wait until 10.  B can be reached right away.
        people = [Person("S"), Person("A", dnd=((3, 10),)), Person("B")]
        prob = Problem(
            people,
            [(0, 1, 4), (0, 2, 1)],
            [Post("pa", (1,)), Post("pb", (2,))],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.makespan, 14)
        self.assertEqual(res.post_times, {"pa": 14, "pb": 1})
        self.assertEqual(simulate(prob, res.calls), res.post_times)


class TestPosts(unittest.TestCase):
    def test_shared_post_single_receiver(self):
        # One post, two members; either one may acknowledge for the post.
        people = [Person("S"), Person("A"), Person("B")]
        prob = Problem(
            people,
            [(0, 1, 6), (0, 2, 2)],
            [Post("desk", (1, 2), required=1)],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 2)  # B alone confirms the post
        self.assertEqual(res.post_times, {"desk": 2})

    def test_two_site_post_needs_both(self):
        people = [Person("S"), Person("A"), Person("B")]
        prob = Problem(
            people,
            [(0, 1, 6), (0, 2, 2)],
            [Post("dual", (1, 2), required=2)],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        # S->B (0-2), S->A (2-8): second site confirms at 8.
        self.assertEqual(res.makespan, 8)
        self.assertEqual(res.post_times, {"dual": 8})
        self.assertEqual(simulate(prob, res.calls), res.post_times)

    def test_mixed_posts(self):
        people = [Person("S"), Person("A"), Person("B"), Person("C")]
        prob = Problem(
            people,
            [(0, 1, 1), (1, 2, 2), (1, 3, 5)],
            [
                Post("front", (1,)),
                Post("back", (2, 3), required=1),
                Post("dual", (2, 3), required=2),
            ],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        # S->A (0-1); A->B (1-3) and then A->C (3-8).
        self.assertEqual(
            res.post_times, {"front": 1, "back": 3, "dual": 8}
        )
        self.assertEqual(res.makespan, 8)
        self.assertEqual(simulate(prob, res.calls), res.post_times)


class TestDeadlineAndInfeasible(unittest.TestCase):
    def test_deadline_exceeded_reports_coverage(self):
        prob = trap_problem(deadline=10)
        res = solve(prob)
        self.assertEqual(res.status, "deadline_exceeded")
        self.assertEqual(res.makespan, 11)  # full plan exists but is too slow
        # Within 10 minutes the night shift cannot be reached: C learns at
        # earliest t=1 and needs a 10-minute call => 11 > 10.
        self.assertEqual(sorted(res.covered_posts), ["post-B", "post-C"])
        self.assertEqual(res.uncovered_posts, ["post-D"])
        cov_times = simulate(prob, res.coverage_calls)
        self.assertEqual(cov_times, res.coverage_post_times)
        for name, t in res.coverage_post_times.items():
            if name in res.covered_posts:
                self.assertIsNotNone(t)
                self.assertLessEqual(t, 10)
            else:
                self.assertIsNone(t)

    def test_deadline_ok_boundary(self):
        prob = trap_problem(deadline=11)
        res = solve(prob)
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.makespan, 11)
        self.assertEqual(sorted(res.covered_posts), ["post-B", "post-C", "post-D"])

    def test_infeasible_isolated_person(self):
        people = [Person("S"), Person("A"), Person("X")]
        prob = Problem(
            people,
            [(0, 1, 2)],
            [Post("pa", (1,)), Post("px", (2,))],
            source=0,
        )
        res = solve(prob)
        self.assertEqual(res.status, "infeasible")
        self.assertIsNone(res.makespan)
        self.assertEqual(res.covered_posts, ["pa"])
        self.assertEqual(res.uncovered_posts, ["px"])
        self.assertEqual(simulate(prob, res.calls), res.post_times)

    def test_infeasible_due_to_permanent_dnd_chain(self):
        # B only reachable via A, but A's DND never ends before B's starts.
        people = [
            Person("S"),
            Person("A", dnd=((0, 100),)),
            Person("B"),
        ]
        prob = Problem(
            people,
            [(0, 1, 1), (1, 2, 1)],
            [Post("pb", (2,))],
            source=0,
            deadline=50,
        )
        res = solve(prob)
        self.assertEqual(res.status, "deadline_exceeded")
        self.assertEqual(res.uncovered_posts, ["pb"])
        self.assertEqual(res.covered_posts, [])


class TestValidation(unittest.TestCase):
    def test_rejects_bad_input(self):
        one = [Person("a")]
        with self.assertRaises(ValueError):
            solve(Problem([], [], []))  # no people
        with self.assertRaises(ValueError):
            solve(Problem([Person(str(i)) for i in range(11)], [], []))
        with self.assertRaises(ValueError):
            solve(Problem(one, [], [], source=1))  # source out of range
        with self.assertRaises(ValueError):
            solve(Problem(one, [(0, 0, 1)], []))  # self loop
        with self.assertRaises(ValueError):
            solve(Problem(one, [(0, 1, 1)], []))  # endpoint out of range
        with self.assertRaises(ValueError):
            solve(Problem([Person("a"), Person("b")], [(0, 1, 0)], []))
        with self.assertRaises(ValueError):
            solve(Problem([Person("a", dnd=((3, 3),))], [], []))
        with self.assertRaises(ValueError):
            solve(Problem([Person("a", dnd=((-1, 3),))], [], []))
        with self.assertRaises(ValueError):
            solve(Problem(one, [], [Post("p", (0,), required=2)]))  # quorum too big
        with self.assertRaises(ValueError):
            solve(Problem(one, [], [Post("p", ())]))  # empty members
        with self.assertRaises(ValueError):
            solve(Problem(one, [], [], deadline=-1))

    def test_duplicate_edges_use_min_duration(self):
        people = [Person("S"), Person("A")]
        prob = Problem(people, [(0, 1, 9), (1, 0, 2)], [Post("pa", (1,))])
        res = solve(prob)
        self.assertEqual(res.makespan, 2)


class TestRandomizedCrossCheck(unittest.TestCase):
    def test_against_minute_stepping_brute_force(self):
        rng = random.Random(20261201)
        horizon = 80
        for trial in range(30):
            n = rng.randint(2, 5)
            people = []
            for i in range(n):
                dnd = []
                if rng.random() < 0.5:
                    s = rng.randint(0, 6)
                    dnd.append((s, s + rng.randint(1, 5)))
                people.append(Person(f"p{i}", tuple(dnd)))
            edges = []
            for i in range(n):
                for j in range(i + 1, n):
                    if rng.random() < 0.5:
                        edges.append((i, j, rng.randint(1, 4)))
            posts = []
            for k in range(rng.randint(1, 3)):
                size = rng.randint(1, min(2, n))
                members = tuple(rng.sample(range(n), size))
                posts.append(Post(f"post{k}", members, rng.randint(1, size)))
            prob = Problem(
                people,
                edges,
                posts,
                source=rng.randrange(n),
                deadline=rng.choice([None, rng.randint(0, 25)]),
            )
            res = solve(prob)
            bf_makespan, bf_cover = brute_force(prob, horizon)

            # 1) Optimal makespan matches the independent brute force.
            self.assertEqual(
                res.makespan,
                bf_makespan,
                f"trial {trial}: makespan mismatch",
            )
            # 2) Max coverage within the deadline matches.
            self.assertEqual(
                len(res.covered_posts),
                bf_cover,
                f"trial {trial}: coverage mismatch",
            )
            # 3) Status is consistent with makespan and deadline.
            if bf_makespan is None:
                self.assertEqual(res.status, "infeasible")
            elif prob.deadline is not None and bf_makespan > prob.deadline:
                self.assertEqual(res.status, "deadline_exceeded")
            else:
                self.assertEqual(res.status, "ok")
            # 4) Every emitted schedule is independently valid and its
            #    derived post times match the reported ones.
            self.assertEqual(simulate(prob, res.calls), res.post_times)
            self.assertEqual(
                simulate(prob, res.coverage_calls), res.coverage_post_times
            )
            if res.status == "ok":
                self.assertEqual(
                    res.makespan,
                    max(res.post_times.values(), default=0),
                )
                self.assertEqual(len(res.uncovered_posts), 0)
            if prob.deadline is not None:
                for name, t in res.coverage_post_times.items():
                    if t is not None:
                        self.assertLessEqual(t, prob.deadline)


if __name__ == "__main__":
    unittest.main()
