"""Five-appliance replay: every single-feeder fault, at every slot.

The problem asks for a room of at most five appliances, a replay of *all*
single-feeder faults on that room, and a statement of which slot and which
phase carries the least spare capacity.  These tests build such a room, plan
it, then verify the replay by recomputing the fault loads by hand.
"""

from __future__ import annotations

import unittest
from fractions import Fraction

from cabinet_planner import SearchStatus, format_fault_replay, format_headroom_table, plan
from cabinet_planner.planner import start_wiring

from fixtures import FEEDERS_5, SOCKETS_5, appliance, scenario


def five_appliance_room():
    """Five appliances rotating their conducting ends across A, B and C.

    Each appliance starts with its main end on A and standby on B, and ends
    with the main end on B and standby on A, so every one of them makes the
    two-hop trip through C.  Each has its own socket pair, since one socket
    holds one end.  All five run on phase 0, which makes the per-phase sums
    easy to check by hand: a five-appliance A trip lands 5 x surge on B/L0.
    """
    return scenario(
        FEEDERS_5,
        SOCKETS_5,
        [
            appliance("u1", 2, 4, ("A1", "B1"), ("B1", "A1"), allowed=("A1", "B1", "C1")),
            appliance("u2", 2, 4, ("A2", "B2"), ("B2", "A2"), allowed=("A2", "B2", "C2")),
            appliance("u3", 2, 4, ("A3", "B3"), ("B3", "A3"), allowed=("A3", "B3", "C3")),
            appliance("u4", 2, 4, ("A4", "B4"), ("B4", "A4"), allowed=("A4", "B4", "C4")),
            appliance("u5", 2, 4, ("A5", "B5"), ("B5", "A5"), allowed=("A5", "B5", "C5")),
        ],
    )


class FiveApplianceReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = five_appliance_room()
        cls.result = plan(cls.sc)

    def test_plan_succeeds(self):
        self.assertEqual(self.result.status, SearchStatus.OK, self.result.diagnosis)

    def test_at_most_five_appliances(self):
        self.assertLessEqual(len(self.sc.appliances), 5)

    def test_every_reported_fault_load_matches_a_manual_sum(self):
        """Recompute nominal and every fault beat at every slot from scratch.

        This deliberately does not call slot_load: it walks the wiring itself,
        applies the hand-over rule, and sums appliance power per (feeder, phase).
        """
        mapping = {n: (m, s) for n, m, s in start_wiring(self.sc)}
        surging_by_slot = {0: None}
        for move in self.result.moves:
            surging_by_slot[move.slot] = move.appliance if move.switched else None
            main, standby = mapping[move.appliance]
            mapping[move.appliance] = (
                (move.destination, standby)
                if move.end == "main"
                else (main, move.destination)
            )
        surging_by_slot[len(self.result.moves) + 1] = None

        mapping = {n: (m, s) for n, m, s in start_wiring(self.sc)}
        for slot in self.result.slots:
            surging = surging_by_slot[slot.slot]
            for faulted in self.sc.feeders:
                for beat, take_over_surge, active_surge in (
                    ("now", True, surging),
                    ("next", False, None),
                ):
                    expected = {key: Fraction(0) for key in slot.nominal}
                    for app in self.sc.appliances:
                        main, standby = mapping[app.name]
                        if self.sc.sockets[main].feeder == faulted:
                            socket = standby
                            power = app.surge if take_over_surge else app.run
                        else:
                            socket = main
                            power = app.surge if app.name == active_surge else app.run
                        sock = self.sc.sockets[socket]
                        expected[(sock.feeder, sock.phase)] += power
                    reported = slot.faults[faulted].now if beat == "now" else slot.faults[faulted].next
                    self.assertEqual(
                        dict(reported), expected,
                        msg=f"slot {slot.slot} fault {faulted} beat {beat}",
                    )
            # advance the wiring after checking this slot
            for move in self.result.moves:
                if move.slot == slot.slot + 1:
                    main, standby = mapping[move.appliance]
                    mapping[move.appliance] = (
                        (move.destination, standby)
                        if move.end == "main"
                        else (main, move.destination)
                    )

    def test_no_slot_exceeds_any_limit(self):
        for slot in self.result.slots:
            for (feeder_name, phase), value in slot.nominal.items():
                self.assertLessEqual(value, self.sc.limit(feeder_name, phase))
            for fault in slot.faults.values():
                for load in (fault.now, fault.next):
                    for (feeder_name, phase), value in load.items():
                        self.assertLessEqual(value, self.sc.limit(feeder_name, phase))

    def test_tightest_names_a_slot_and_a_phase(self):
        tightest = self.result.tightest()
        self.assertIsNotNone(tightest)
        self.assertGreaterEqual(tightest.slot, 0)
        self.assertIn(tightest.phase, (0, 1, 2))
        self.assertIn(tightest.feeder, self.sc.feeders)
        # It must be the true minimum over the logged loads.
        mins = []
        for slot in self.result.slots:
            for (feeder_name, phase), value in slot.nominal.items():
                mins.append(self.sc.limit(feeder_name, phase) - value)
            for fault in slot.faults.values():
                for load in (fault.now, fault.next):
                    for (feeder_name, phase), value in load.items():
                        mins.append(self.sc.limit(feeder_name, phase) - value)
        self.assertEqual(tightest.spare, min(mins))

    def test_tightest_is_at_the_start_since_all_appliances_share_feeders(self):
        # At the start all three phase-0 appliances conduct from A1 while their
        # standbys sit on B1: an A trip lands 3 x surge = 12 on B/L0, exactly
        # the limit, so spare is 0 there and that is the tightest point.
        tightest = self.result.tightest()
        self.assertEqual(tightest.slot, 0)
        self.assertEqual(tightest.feeder, "B")
        self.assertEqual(tightest.phase, 0)
        self.assertEqual(tightest.situation, "fault:A:now")
        self.assertEqual(tightest.spare, Fraction(0))

    def test_reports_are_renderable(self):
        replay = format_fault_replay(self.result)
        table = format_headroom_table(self.result)
        self.assertIn("if A trips", replay)
        self.assertIn("if B trips", replay)
        self.assertIn("if C trips", replay)
        self.assertIn("fault:A:now", table)
        self.assertTrue(table.splitlines()[1].startswith("0 "), table)


class FiveApplianceSingleMove(unittest.TestCase):
    def test_five_safe_appliances_need_no_move(self):
        """A five-appliance room already at its target: zero moves."""
        sc = scenario(
            FEEDERS_5,
            SOCKETS_5,
            [
                appliance("u1", 2, 4, ("A1", "B1"), ("A1", "B1")),
                appliance("u2", 2, 4, ("A2", "B2"), ("A2", "B2")),
                appliance("u3", 2, 4, ("A3", "C3"), ("A3", "C3")),
                appliance("u4", 2, 4, ("A4", "B4"), ("A4", "B4")),
                appliance("u5", 2, 4, ("A5", "C5"), ("A5", "C5")),
            ],
        )
        result = plan(sc)
        self.assertEqual(result.status, SearchStatus.OK, result.diagnosis)
        self.assertEqual(len(result.moves), 0)


if __name__ == "__main__":
    unittest.main()
