"""Property tests: optimality and load reporting, on randomised small rooms.

These complement the hand-built cases.  They generate many small random rooms
and assert two properties that a hand-written example can easily miss:

* the planner's move count equals an *uninformed* BFS over the same rule, so
  the A* heuristic never makes the answer longer than the true optimum;
* every reported nominal and fault load equals a from-scratch recomputation
  from the wiring, so the report cannot drift from the safety predicate.
"""

from __future__ import annotations

import random
import unittest
from collections import deque
from fractions import Fraction

from cabinet_planner import check_slot, plan
from cabinet_planner.model import Appliance, EndPair, Feeder, Scenario, Socket
from cabinet_planner.planner import _successors, start_wiring, target_wiring

FEEDERS = ("A", "B", "C")
PHASES = (0, 1, 2)


def random_room(rng):
    feeders = rng.sample(FEEDERS, rng.choice([2, 3]))
    sockets = []
    for feeder in feeders:
        for phase in rng.sample(PHASES, rng.choice([1, 2])):
            sockets.append(Socket(name=f"{feeder}{phase}", feeder=feeder, phase=phase))
    if len(sockets) < 4:
        return None
    names = [s.name for s in sockets]
    limits = {
        feeder: {
            p: rng.choice([4, 6, 8, 10])
            for p in sorted({s.phase for s in sockets if s.feeder == feeder})
        }
        for feeder in feeders
    }
    sockets_map = {s.name: s for s in sockets}
    feeder_objs = {f: Feeder(name=f, limits=limits[f]) for f in feeders}

    appliances = []
    used: set[str] = set()
    for i in range(min(rng.choice([2, 3]), len(names) // 2)):
        free = [n for n in names if n not in used]
        if len(free) < 4:
            break
        rng.shuffle(free)
        start_pair, target_pair = (free[0], free[1]), (free[2], free[3])
        if sockets_map[start_pair[0]].feeder == sockets_map[start_pair[1]].feeder:
            used.update(start_pair)
            continue
        if sockets_map[target_pair[0]].feeder == sockets_map[target_pair[1]].feeder:
            used.update(target_pair)
            continue
        used.update(start_pair)
        used.update(target_pair)
        run = rng.choice([1, 2, 3])
        surge = run + rng.choice([0, 1, 2])
        allowed = tuple(
            sorted(set(start_pair + target_pair + tuple(rng.sample(free, min(2, len(free))))))
        )
        appliances.append(
            Appliance(
                name=f"u{i}",
                run=run,
                surge=surge,
                start=EndPair(*start_pair),
                target=EndPair(*target_pair),
                allowed=allowed,
            )
        )
    if not appliances:
        return None
    return Scenario(feeders=feeder_objs, sockets=sockets_map, appliances=tuple(appliances))


def endpoints_safe(sc) -> bool:
    return not check_slot(sc, start_wiring(sc), None)[1] and not check_slot(
        sc, target_wiring(sc), None
    )[1]


def bfs_length(sc):
    start, target = start_wiring(sc), target_wiring(sc)
    seen = {start}
    queue = deque([(start, 0)])
    while queue:
        wiring, dist = queue.popleft()
        if wiring == target:
            return dist
        for _, nxt in _successors(sc, wiring):
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, dist + 1))
    return None


def recompute_slot(sc, wiring, surging):
    """Nominal and every-fault (now, next) loads, computed from the wiring."""
    main_of = {n: m for n, m, _ in wiring}
    standby_of = {n: s for n, _, s in wiring}

    def add(choose):
        load: dict[tuple[str, int], Fraction] = {}
        for app in sc.appliances:
            socket, power = choose(app)
            sock = sc.sockets[socket]
            key = (sock.feeder, sock.phase)
            load[key] = load.get(key, Fraction(0)) + power
        return load

    nominal = add(lambda a: (main_of[a.name], a.surge if a.name == surging else a.run))
    faults = {}
    for faulted in sc.feeders:
        def now(a, f=faulted):
            if sc.sockets[main_of[a.name]].feeder == f:
                return standby_of[a.name], a.surge
            return main_of[a.name], (a.surge if a.name == surging else a.run)

        def nxt(a, f=faulted):
            if sc.sockets[main_of[a.name]].feeder == f:
                return standby_of[a.name], a.run
            return main_of[a.name], a.run

        faults[faulted] = (add(now), add(nxt))
    return nominal, faults


def nonzero(d):
    return {k: v for k, v in d.items() if v != 0}


class RandomisedOptimality(unittest.TestCase):
    def test_move_count_never_exceeds_bfs_optimum(self):
        rng = random.Random(20261129)
        checked = 0
        attempts = 0
        while checked < 60 and attempts < 4000:
            attempts += 1
            sc = random_room(rng)
            if sc is None or not endpoints_safe(sc):
                continue
            result = plan(sc)
            expected = bfs_length(sc)
            checked += 1
            if expected is None:
                self.assertEqual(result.status, "unreachable", msg=f"room #{checked}")
            else:
                self.assertTrue(result.ok, msg=f"room #{checked}")
                self.assertEqual(len(result.moves), expected, msg=f"room #{checked}")
        self.assertGreaterEqual(checked, 40, "too few random rooms were usable")


class RandomisedLoadReporting(unittest.TestCase):
    def test_every_reported_load_matches_recomputation(self):
        rng = random.Random(7717)
        checked = 0
        while checked < 40:
            sc = random_room(rng)
            if sc is None:
                continue
            result = plan(sc)
            if not result.ok:
                continue
            checked += 1
            mapping = {n: (m, s) for n, m, s in start_wiring(sc)}
            for slot in result.slots:
                wiring = tuple((n, *mapping[n]) for n in mapping)
                nominal, faults = recompute_slot(sc, wiring, slot.surging)
                self.assertEqual(nonzero(slot.nominal), nonzero(nominal))
                for faulted in sc.feeders:
                    now, nxt = faults[faulted]
                    self.assertEqual(nonzero(slot.faults[faulted].now), nonzero(now))
                    self.assertEqual(nonzero(slot.faults[faulted].next), nonzero(nxt))
                for move in result.moves:
                    if move.slot == slot.slot + 1:
                        main, standby = mapping[move.appliance]
                        mapping[move.appliance] = (
                            (move.destination, standby)
                            if move.end == "main"
                            else (main, move.destination)
                        )
        self.assertGreaterEqual(checked, 30, "too few random rooms produced a plan")


if __name__ == "__main__":
    unittest.main()
