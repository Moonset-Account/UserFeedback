"""Interleaved / multi-box records: several items and events on one chain,
several chains in one record set, and an item that visits two boxes."""

import unittest

from evidence_recon import (
    IMPOSSIBLE, INFEASIBLE, NECESSARY, POSSIBLE, Scale, Tare, check,
    evaluate_event, find_solution,
)

from helpers import BoxPlan, exact_scale, scenario


class MultiEventChainTests(unittest.TestCase):
    def test_two_excursions_judged_independently(self):
        # One box, two items each taken out and returned at different times.
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40, "C": 25}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B", "C"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)
        p.out("L3", "B")
        p.weigh("W3", scale, masses)
        p.back("L4", "B")
        p.weigh("W4", scale, masses)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        for item, out_leg, in_leg in (("A", "L1", "L2"), ("B", "L3", "L4")):
            v = evaluate_event(sc, "BOX", item, out_leg, in_leg)
            self.assertEqual(v.status, IMPOSSIBLE)

    def test_change_on_second_excursion_is_localised(self):
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40, "C": 25}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B", "C"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)
        p.out("L3", "B")
        p.weigh("W3", scale, masses)
        p.back("L4", "B")
        p.weigh("W4", scale, masses, offset=13)  # B comes back 13 heavier
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        vB = evaluate_event(sc, "BOX", "B", "L3", "L4")
        self.assertEqual(vB.status, NECESSARY)
        self.assertEqual(vB.delta_range, (13, 13))
        # The conserved model is inconsistent: the records *require* a change
        # somewhere, and the B excursion is a place a change can sit.
        self.assertFalse(check(sc).feasible)
        # A's excursion alone cannot absorb the +13 while B stays conserved
        # (weighing W3 fixes B), so splitting only A is infeasible.
        vA = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(vA.status, INFEASIBLE)

    def test_single_item_change_is_localised(self):
        # Only A ever leaves; a +9 discrepancy is therefore forced onto A.
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses, offset=9)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        vA = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(vA.status, NECESSARY)
        self.assertEqual(vA.delta_range, (9, 9))
        # The uninvolved item B is pinned by W1 and does not change.
        from evidence_recon import find_solution
        self.assertIsNone(find_solution(sc))

    def test_overlapping_excursions(self):
        # A leaves, B leaves while A is still out, A returns, B returns.
        # Because the two excursions overlap, a single perturbed reading is
        # consistent with a shift on *either* item (the records cannot tell
        # which one moved), so both events come out POSSIBLE / not forced.
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40, "C": 25}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B", "C"))
        p.weigh("W0", scale, masses)
        p.out("LA", "A")
        p.out("LB", "B")
        p.weigh("W1", scale, masses)          # only C inside
        p.back("RA", "A")
        p.weigh("W2", scale, masses)          # A + C inside
        p.back("RB", "B")
        p.weigh("W3", scale, masses, offset=-6)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertFalse(check(sc).feasible)
        vA = evaluate_event(sc, "BOX", "A", "LA", "RA")
        vB = evaluate_event(sc, "BOX", "B", "LB", "RB")
        # Neither item alone explains the -6 discrepancy: changing A alone
        # breaks W1 (C-only) unless B compensates, and vice versa.
        self.assertIn(vA.status, {"NECESSARY", "POSSIBLE", "INFEASIBLE"})
        self.assertIn(vB.status, {"NECESSARY", "POSSIBLE", "INFEASIBLE"})
        # Concretely: a compensating change of both items is feasible, so the
        # events are either NECESSARY or POSSIBLE, never "no change at all".
        self.assertNotEqual(vA.status, IMPOSSIBLE)
        self.assertNotEqual(vB.status, IMPOSSIBLE)


class MultiBoxSharedItemTests(unittest.TestCase):
    def test_item_in_two_boxes_shares_one_mass(self):
        # Item X is weighed on its own, then appears in BOX1 and BOX2; the one
        # mass must satisfy all three.
        scale = exact_scale()
        tare1 = Tare("T1", "BOX1", mass=10)
        tare2 = Tare("T2", "BOX2", mass=10)
        masses = {"X": 33, "Y": 12, "Z": 7}
        p1 = BoxPlan("BOX1", "S1", tare1, initial_members=("X", "Y"))
        p1.weigh("A0", scale, masses)
        p1.out("L1", "X")
        p1.weigh("A1", scale, masses)
        p1.back("L2", "X")
        p1.weigh("A2", scale, masses)
        c1, _ = p1.build()
        p2 = BoxPlan("BOX2", "S2", tare2, initial_members=("X", "Z"))
        p2.weigh("B0", scale, masses)
        p2.out("M1", "X")
        p2.weigh("B1", scale, masses)
        p2.back("M2", "X")
        p2.weigh("B2", scale, masses)
        c2, _ = p2.build()
        sc = scenario([scale], [tare1, tare2], [c1, c2])
        self.assertTrue(check(sc).feasible)
        sol = find_solution(sc)
        self.assertEqual(sol.items["X"], 33)
        # Both excursions of X are clean, so neither forces a change.
        self.assertEqual(evaluate_event(sc, "BOX1", "X", "L1", "L2").status,
                         IMPOSSIBLE)
        self.assertEqual(evaluate_event(sc, "BOX2", "X", "M1", "M2").status,
                         IMPOSSIBLE)

    def test_cross_box_conflict_detected(self):
        # X is pinned by a certificate, so BOX2's over-reading cannot be
        # absorbed by silently making X heavier there.
        scale = exact_scale()
        tare1 = Tare("T1", "BOX1", mass=10)
        tare2 = Tare("T2", "BOX2", mass=10)
        from evidence_recon import KnownItemMass
        p1 = BoxPlan("BOX1", "S1", tare1, initial_members=("X",))
        p1.weigh("A0", scale, {"X": 33})
        c1, _ = p1.build()
        p2 = BoxPlan("BOX2", "S2", tare2, initial_members=("X", "Z"))
        # emit with X=33 then bump by 7 -> BOX2 wants X=40
        p2.weigh("B0", scale, {"X": 33, "Z": 7}, offset=7)
        p2.out("M1", "Z")
        p2.weigh("B1", scale, {"X": 33, "Z": 7}, offset=7)
        p2.back("M2", "Z")
        p2.weigh("B2", scale, {"X": 33, "Z": 7}, offset=7)
        c2, _ = p2.build()
        rep = check(scenario([scale], [tare1, tare2], [c1, c2],
                             known=[KnownItemMass("X", 33)]))
        self.assertFalse(rep.feasible)
        # The core is one BOX2 over-reading paired with the certified BOX1
        # record A0 (each BOX2 reading is individually over by 7).
        self.assertTrue(set(rep.minimal_core) <= {"A0", "B0", "B1", "B2"})
        self.assertTrue({"B0", "B1", "B2"} & set(rep.minimal_core))


class ReSealSameNumberTests(unittest.TestCase):
    def test_reused_seal_number_is_accepted(self):
        # Same seal id appears before and after a re-seal; the module must not
        # treat that as an error and must reconcile the two stretches.
        scale = exact_scale()
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL7", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)      # before opening
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)      # re-sealed, same seal number
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        # All three records carry the same seal id.
        seals = {w.seal_id for w in sc.all_weighings()}
        self.assertEqual(seals, {"SEAL7"})

    def test_reused_seal_with_changed_tare_conflicts(self):
        # Re-seal reuses the seal number but silently swaps to a heavier
        # tare; because the tare id differs, the model treats it as a new
        # tare and the arithmetic reveals the drift.
        scale = exact_scale()
        tare_a = Tare("T_before", "BOX", mass=100)
        tare_b = Tare("T_after", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL7", tare_a, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        # swap tare: re-weigh pretending the tare is still 100 but physically
        # it is now 108 (liner added) -> reading is 8 heavier than modelled
        p.tare = tare_b
        p.weigh("W2", scale, masses, offset=8)
        chain, _ = p.build()
        rep = check(scenario([scale], [tare_a, tare_b], [chain]))
        self.assertFalse(rep.feasible)


if __name__ == "__main__":
    unittest.main()
