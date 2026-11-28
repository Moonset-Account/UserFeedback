"""Core planning behaviour: safety at every slot, optimality, and failure modes."""

from __future__ import annotations

import unittest
from fractions import Fraction

from cabinet_planner import SearchStatus, plan, slot_headroom
from cabinet_planner.planner import make_wiring, start_wiring, target_wiring

from fixtures import (
    FEEDERS_2x1,
    FEEDERS_3x2,
    SOCKETS_2x1,
    SOCKETS_3x2,
    appliance,
    feeder,
    scenario,
    socket,
)


def three_feeder_swap():
    """Two appliances swapping main/standby across feeders A and B, via C."""
    return scenario(
        FEEDERS_3x2,
        SOCKETS_3x2,
        [
            appliance("srv", 3, 5, ("A1", "B1"), ("B1", "A1")),
            appliance("nas", 2, 4, ("A2", "B2"), ("B2", "A2")),
        ],
    )


class ReachablePlan(unittest.TestCase):
    def setUp(self):
        self.sc = three_feeder_swap()
        self.result = plan(self.sc)

    def test_status_is_ok(self):
        self.assertEqual(self.result.status, SearchStatus.OK)
        self.assertTrue(self.result.ok)

    def test_reaches_target(self):
        mapping = {n: (m, s) for n, m, s in start_wiring(self.sc)}
        for move in self.result.moves:
            main, standby = mapping[move.appliance]
            mapping[move.appliance] = (
                (move.destination, standby)
                if move.end == "main"
                else (main, move.destination)
            )
        self.assertEqual(make_wiring(self.sc, mapping), target_wiring(self.sc))

    def test_one_end_moves_per_slot_and_slots_are_consecutive(self):
        self.assertEqual([m.slot for m in self.result.moves], list(range(1, len(self.result.moves) + 1)))

    def test_every_slot_of_the_report_is_safe(self):
        """Independent re-check of every replayed slot, not trusting the search."""
        self.assertEqual([s.slot for s in self.result.slots], list(range(len(self.result.moves) + 2)))
        for slot in self.result.slots:
            for (feeder_name, phase), value in slot.nominal.items():
                self.assertLessEqual(value, self.sc.limit(feeder_name, phase))
            for faulted, fault in slot.faults.items():
                for load in (fault.now, fault.next):
                    for (feeder_name, phase), value in load.items():
                        self.assertLessEqual(
                            value,
                            self.sc.limit(feeder_name, phase),
                            msg=f"slot {slot.slot} fault {faulted} on {feeder_name}/L{phase}",
                        )

    def test_interleaving_holds_in_every_slot(self):
        """Both ends of each appliance stay on different feeders at every slot."""
        mapping = {n: (m, s) for n, m, s in start_wiring(self.sc)}
        for move in self.result.moves:
            main, standby = mapping[move.appliance]
            mapping[move.appliance] = (
                (move.destination, standby)
                if move.end == "main"
                else (main, move.destination)
            )
            for name, (m, s) in mapping.items():
                self.assertNotEqual(
                    self.sc.sockets[m].feeder, self.sc.sockets[s].feeder, msg=name
                )

    def test_it_actually_uses_a_third_feeder(self):
        feeders_used = set()
        mapping = {n: (m, s) for n, m, s in start_wiring(self.sc)}
        for move in self.result.moves:
            feeders_used.add(self.sc.sockets[move.destination].feeder)
            main, standby = mapping[move.appliance]
            mapping[move.appliance] = (
                (move.destination, standby)
                if move.end == "main"
                else (main, move.destination)
            )
        self.assertIn("C", feeders_used)


class Optimality(unittest.TestCase):
    def test_bfs_length_matches_an_independent_exhaustive_search(self):
        """A second, deliberately naive search must agree on the minimum length.

        This search shares no pruning or bookkeeping with the planner: it
        enumerates every reachable wiring breadth-first, and decides safety by
        recomputing the per-phase sums from scratch at each slot.
        """
        sc = three_feeder_swap()
        result = plan(sc)
        self.assertTrue(result.ok)

        frontier = {start_wiring(sc)}
        seen = set(frontier)
        depth = 0
        found = start_wiring(sc) == target_wiring(sc)
        while frontier and not found and depth < 20:
            depth += 1
            nxt_frontier = set()
            for wiring in frontier:
                for candidate, moved_main in self._naive_moves(sc, wiring):
                    if candidate in seen:
                        continue
                    seen.add(candidate)
                    if candidate == target_wiring(sc):
                        found = True
                        break
                    nxt_frontier.add(candidate)
                if found:
                    break
            frontier = nxt_frontier
        self.assertTrue(found, "independent search found no path")
        self.assertEqual(depth, len(result.moves))

    def _naive_moves(self, sc, wiring):
        """Every single-end move whose resulting slot is safe, recomputed by hand."""
        occupied = set()
        for _, main, standby in wiring:
            occupied.update((main, standby))
        out = []
        for name, main, standby in wiring:
            app = sc.appliance_by_name(name)
            for end, current, other in (("main", main, standby), ("standby", standby, main)):
                for dest in app.allowed:
                    if dest in occupied or dest in (main, standby):
                        continue
                    new_main, new_standby = (dest, standby) if end == "main" else (main, dest)
                    candidate = tuple(
                        (n, new_main, new_standby) if n == name else (n, mn, st)
                        for n, mn, st in wiring
                    )
                    surging = name if end == "main" else None
                    if self._safe(sc, candidate, surging):
                        out.append((candidate, end))
        return out

    def _safe(self, sc, wiring, surging):
        if any(sc.sockets[m].feeder == sc.sockets[s].feeder for _, m, s in wiring):
            return False
        slots = {sock for _, m, s in wiring for sock in (m, s)}
        if len(slots) != 2 * len(wiring):
            return False
        main_of = {n: m for n, m, _ in wiring}
        standby_of = {n: s for n, _, s in wiring}

        def totals(conduct):
            load = {}
            for app in sc.appliances:
                sock = sc.sockets[conduct(app)]
                key = (sock.feeder, sock.phase)
                load[key] = load.get(key, Fraction(0)) + (
                    app.surge if app.name == surging else app.run
                )
            return load

        def fits(load):
            return all(v <= sc.limit(f, p) for (f, p), v in load.items())

        if not fits(totals(lambda app: main_of[app.name])):
            return False
        for faulted in sc.feeders:
            for surging_now in (True, False):
                def conduct(name, faulted=faulted):
                    if sc.sockets[main_of[name]].feeder != faulted:
                        return main_of[name]
                    return standby_of[name]
                load = {}
                for app in sc.appliances:
                    sock = sc.sockets[conduct(app.name)]
                    key = (sock.feeder, sock.phase)
                    if sc.sockets[main_of[app.name]].feeder == faulted:
                        power = app.surge if surging_now else app.run
                    else:
                        power = app.surge if app.name == surging else app.run
                    load[key] = load.get(key, Fraction(0)) + power
                if not fits(load):
                    return False
        return True


class IdenticalStartAndTarget(unittest.TestCase):
    def test_zero_moves(self):
        sc = scenario(
            FEEDERS_3x2,
            SOCKETS_3x2,
            [appliance("s", 3, 5, ("A1", "B1"), ("A1", "B1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.OK)
        self.assertEqual(result.moves, ())
        self.assertEqual(len(result.slots), 1)


class StartUnsafe(unittest.TestCase):
    def test_over_capacity_at_start(self):
        sc = scenario(
            [feeder("A", {0: 10}), feeder("B", {0: 10})],
            [socket("A1", "A", 0), socket("B1", "B", 0)],
            [appliance("s", 12, 12, ("A1", "B1"), ("A1", "B1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.START_UNSAFE)
        self.assertTrue(result.diagnosis)
        self.assertTrue(all(d.startswith("start:") for d in result.diagnosis))

    def test_start_with_both_ends_on_one_feeder(self):
        sc = scenario(
            FEEDERS_3x2,
            SOCKETS_3x2,
            [appliance("s", 1, 1, ("A1", "A2"), ("B1", "C1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.START_UNSAFE)

    def test_fault_overload_at_start_even_when_nominal_fits(self):
        """Nominal fits, but a single feeder trip does not.

        x runs 9 from A1 (A/L0 limit 10, nominal spare 1).  B/L0 already
        carries y at 3.  If A trips, x's 9 lands on its standby B1 beside y's
        3, making 12 > 10; so the start is unsafe by the fault test alone.
        The start and target wirings are the same here, so no path can help.
        """
        sc = scenario(
            [feeder("A", {0: 10}), feeder("B", {0: 10}), feeder("C", {0: 10})],
            [
                socket("A1", "A", 0),
                socket("B1", "B", 0),
                socket("B2", "B", 0),
                socket("C1", "C", 0),
            ],
            [
                appliance("x", 9, 9, ("A1", "B1"), ("A1", "B1")),
                appliance("y", 3, 3, ("B2", "C1"), ("B2", "C1")),
            ],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.START_UNSAFE)
        self.assertTrue(any("fault 'A'" in d for d in result.diagnosis), result.diagnosis)


class TargetUnsafe(unittest.TestCase):
    def test_target_over_capacity_but_start_safe(self):
        """Start is safe (6 on B1 fits B/L0=10), the target puts 6 on A1 whose
        limit is 5, so the target wiring is unsafe while the start is not."""
        sc = scenario(
            [feeder("A", {0: 5}), feeder("B", {0: 10}), feeder("C", {0: 10})],
            [
                socket("A1", "A", 0),
                socket("B1", "B", 0),
                socket("C1", "C", 0),
            ],
            [appliance("s", 6, 6, ("B1", "C1"), ("A1", "B1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.TARGET_UNSAFE)
        self.assertTrue(any("target:" in d for d in result.diagnosis))

    def test_start_and_target_both_unsafe(self):
        sc = scenario(
            [feeder("A", {0: 5}), feeder("B", {0: 5})],
            [socket("A1", "A", 0), socket("B1", "B", 0)],
            [appliance("s", 9, 9, ("A1", "B1"), ("B1", "A1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.BOTH_UNSAFE)


class MiddleUnreachable(unittest.TestCase):
    def test_two_feeders_cannot_swap_ends(self):
        """With only A and B, every safe wiring keeps the two ends apart, so
        main and standby can never trade feeders: start and target are each
        safe, yet no safe path exists."""
        sc = scenario(
            FEEDERS_2x1,
            SOCKETS_2x1,
            [appliance("s", 3, 5, ("A1", "B1"), ("B1", "A1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.UNREACHABLE)
        self.assertIn("exhausted", result.diagnosis[0])

    def test_allowed_list_can_block_the_only_bridge(self):
        """Three feeders exist, but the appliance may not use C, and without C
        the ends cannot trade feeders."""
        sc = scenario(
            FEEDERS_3x2,
            SOCKETS_3x2,
            [
                appliance(
                    "s",
                    3,
                    5,
                    ("A1", "B1"),
                    ("B1", "A1"),
                    allowed=["A1", "A2", "B1", "B2"],
                )
            ],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.UNREACHABLE)


class HeadroomReporting(unittest.TestCase):
    def test_tightest_points_at_a_real_minimum(self):
        sc = three_feeder_swap()
        result = plan(sc)
        tightest = result.tightest()
        self.assertIsNotNone(tightest)
        computed = [
            slot_headroom(sc, slot) for slot in result.slots
        ]
        self.assertEqual(tightest.spare, min(h.spare for h in computed))
        self.assertIn(tightest.feeder, sc.feeders)
        self.assertIn(tightest.phase, (0, 1, 2))

    def test_start_fault_is_charged_at_surge_on_the_beat(self):
        """No move happens, yet the start itself must survive an A trip, and the
        take-over is charged at surge on that very beat: B/L0 becomes 9, so the
        minimum spare is 1, not the 6 the steady state alone would suggest."""
        sc = scenario(
            FEEDERS_3x2,
            SOCKETS_3x2,
            [appliance("s", 4, 9, ("A1", "B1"), ("A1", "B1"))],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.OK)
        tightest = result.tightest()
        self.assertEqual(tightest.spare, Fraction(1))
        self.assertEqual(tightest.situation, "fault:A:now")
        self.assertEqual(tightest.feeder, "B")
        # The settled (next beat) load really is only 4, spare 6.
        fault_a = result.slots[0].faults["A"]
        self.assertEqual(fault_a.next[("B", 0)], Fraction(4))
        self.assertEqual(fault_a.now[("B", 0)], Fraction(9))


if __name__ == "__main__":
    unittest.main()
