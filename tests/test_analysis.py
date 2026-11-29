"""End-to-end tests of check() and evaluate_event() on synthetic records.

Every scenario is generated from true masses so that, unless a test perturbs
one reading on purpose, the records are consistent by construction.
"""

import unittest

from evidence_recon import (
    IN, OUT, IMPOSSIBLE, INFEASIBLE, NECESSARY, POSSIBLE, Scale, Tare,
    check, evaluate_event, find_solution,
)

from helpers import BoxPlan, exact_scale, scenario


class BasicConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.scale = exact_scale()
        self.tare = Tare("T1", "BOX", mass=100)
        self.masses = {"A": 30, "B": 40, "C": 25}

    def _two_item_box(self, offsets=None):
        offsets = offsets or {}
        p = BoxPlan("BOX", "SEAL1", self.tare, initial_members=("A", "B"))
        p.weigh("W0", self.scale, self.masses, offset=offsets.get("W0", 0))
        p.out("L1", "A")
        p.weigh("W1", self.scale, self.masses, offset=offsets.get("W1", 0))
        p.back("L2", "A")
        p.weigh("W2", self.scale, self.masses, offset=offsets.get("W2", 0))
        chain, _ = p.build()
        return scenario([self.scale], [self.tare], [chain])

    def test_clean_records_are_feasible(self):
        sc = self._two_item_box()
        rep = check(sc)
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.triggered_records, [])

    def test_clean_excursion_is_impossible_to_call_a_change(self):
        sc = self._two_item_box()
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, IMPOSSIBLE)
        self.assertEqual(v.delta_range, (0, 0))

    def test_solution_recovers_true_masses(self):
        sc = self._two_item_box()
        sol = find_solution(sc)
        self.assertIsNotNone(sol)
        self.assertEqual(sol.items["A"], 30)
        self.assertEqual(sol.items["B"], 40)
        self.assertEqual(sol.tares["T1"], 100)
        self.assertEqual(sol.biases["S1"], 0)

    def test_no_solution_returns_none(self):
        sc = self._two_item_box(offsets={"W2": 50})  # A would need a new mass
        # Conservative model: A's mass is single -> infeasible.
        self.assertIsNone(find_solution(sc))
        self.assertFalse(check(sc).feasible)


class ThreeValuedEventTests(unittest.TestCase):
    def setUp(self):
        self.tare = Tare("T1", "BOX", mass=100)

    def _box(self, scale, returned_offset=0, masses=None):
        masses = masses or {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL1", self.tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        # W2 read as though A still weighed 30, optionally nudged.
        p.weigh("W2", scale, masses, offset=returned_offset)
        chain, _ = p.build()
        return scenario([scale], [self.tare], [chain])

    def test_exact_scale_forbids_claiming_a_change(self):
        v = evaluate_event(self._box(exact_scale()), "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, IMPOSSIBLE)
        self.assertFalse(v.change_forced)

    def test_precision_2_allows_but_does_not_force(self):
        scale = Scale("S1", ((0, 0),), 2)
        v = evaluate_event(self._box(scale), "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, POSSIBLE)
        lo, hi = v.delta_range
        self.assertLessEqual(lo, 0)
        self.assertGreaterEqual(hi, 0)
        self.assertTrue(hi > 0 or lo < 0)

    def test_forced_change_is_necessary(self):
        # W2 reads 7 units heavier than before the excursion.
        v = evaluate_event(self._box(exact_scale(), returned_offset=7),
                           "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, NECESSARY)
        self.assertEqual(v.delta_range, (7, 7))
        self.assertTrue(v.change_forced)

    def test_forced_change_negative_direction(self):
        v = evaluate_event(self._box(exact_scale(), returned_offset=-9),
                           "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, NECESSARY)
        self.assertEqual(v.delta_range, (-9, -9))

    def test_change_range_widened_by_precision(self):
        scale = Scale("S1", ((0, 0),), 4)
        v = evaluate_event(self._box(scale, returned_offset=10),
                           "BOX", "A", "L1", "L2")
        # half-precision is 2 on each reading, so delta spans [6, 14].
        self.assertEqual(v.status, NECESSARY)
        self.assertEqual(v.delta_range, (6, 14))

    def test_change_range_touching_zero_is_not_forced(self):
        scale = Scale("S1", ((0, 0),), 4)
        v = evaluate_event(self._box(scale, returned_offset=2),
                           "BOX", "A", "L1", "L2")
        # delta in [-2, 6]: zero is attainable, so a change is only possible.
        self.assertEqual(v.status, POSSIBLE)
        self.assertEqual(v.delta_range, (-2, 6))


class BiasSharingTests(unittest.TestCase):
    def test_same_scale_bias_cancels_in_uniform_offset(self):
        # A constant bias on the scale shifts every reading equally; the event
        # delta must be unaffected.
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        scale = Scale("S1", ((-5, 5),), 1)
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses, bias=3)
        p.out("L1", "A")
        p.weigh("W1", scale, masses, bias=3)
        p.back("L2", "A")
        p.weigh("W2", scale, masses, bias=3)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, IMPOSSIBLE)

    def test_bias_group_links_two_scales(self):
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        # Two scale ids declared to share one bias; both readings carry +4.
        # Item masses are certified so the shared bias is identifiable.
        sA = Scale("S_A", ((-6, 6),), 1, bias_group="G")
        sB = Scale("S_B", ((-6, 6),), 1, bias_group="G")
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", sA, masses, bias=4)
        p.out("L1", "A")
        p.weigh("W1", sB, masses, bias=4)  # moved to the linked scale
        p.back("L2", "A")
        p.weigh("W2", sA, masses, bias=4)
        chain, _ = p.build()
        from evidence_recon import KnownItemMass
        sc = scenario([sA, sB], [tare], [chain],
                      known=[KnownItemMass("A", 30), KnownItemMass("B", 40)])
        self.assertTrue(check(sc).feasible)
        sol = find_solution(sc)
        self.assertEqual(sol.biases["G"], 4)

    def test_unlinked_scales_cannot_share_a_hidden_offset(self):
        # Scale B is exact, so a reading +4 above the true contents cannot be
        # absorbed by a bias; with certified item masses it cannot be absorbed
        # by the items either, so the record set is inconsistent.
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        sA = Scale("S_A", ((0, 0),), 1)
        sB = Scale("S_B", ((0, 0),), 1)
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", sA, masses)
        p.out("L1", "A")
        p.weigh("W1", sB, masses, bias=4)  # sB has no allowance for +4
        p.back("L2", "A")
        p.weigh("W2", sA, masses)
        chain, _ = p.build()
        from evidence_recon import KnownItemMass
        sc = scenario([sA, sB], [tare], [chain],
                      known=[KnownItemMass("A", 30), KnownItemMass("B", 40)])
        rep = check(sc)
        self.assertFalse(rep.feasible)


class TareToleranceTests(unittest.TestCase):
    def test_tare_with_tolerance_absorbs_small_shift(self):
        # Same physical tare id across a re-seal, but its mass may drift +/-2.
        tare = Tare("T1", "BOX", mass=100, tolerance=2)
        masses = {"A": 30, "B": 40}
        scale = exact_scale()
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)

    def test_unknown_tare_is_fitted(self):
        tare = Tare("T1", "BOX")  # mass unknown
        masses = {"A": 30, "B": 40}
        scale = exact_scale()
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses, bias=0)  # reading = contents + tare
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        # Reading used tare.mass == 0 when emitting, so the fitted tare is 0.
        sc = scenario([scale], [tare], [chain])
        self.assertTrue(check(sc).feasible)
        sol = find_solution(sc)
        self.assertEqual(sol.tares["T1"], 0)


class KnownItemMassTests(unittest.TestCase):
    def test_exact_certificate_constrains_item(self):
        tare = Tare("T1", "BOX", mass=0)
        scale = exact_scale()
        masses = {"D": 55, "E": 20}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("D", "E"))
        p.weigh("W0", scale, masses)
        p.out("L1", "D")
        p.weigh("W1", scale, masses)
        p.back("L2", "D")
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        from evidence_recon import KnownItemMass
        sc = scenario([scale], [tare], [chain],
                      known=[KnownItemMass("D", 55)])
        self.assertTrue(check(sc).feasible)
        sol = find_solution(sc)
        self.assertEqual(sol.items["D"], 55)

    def test_certificate_contradiction_is_caught(self):
        tare = Tare("T1", "BOX", mass=0)
        scale = exact_scale()
        masses = {"D": 55, "E": 20}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("D", "E"))
        p.weigh("W0", scale, masses)
        p.out("L1", "D")
        p.weigh("W1", scale, masses)
        p.back("L2", "D")
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        from evidence_recon import KnownItemMass
        sc = scenario([scale], [tare], [chain],
                      known=[KnownItemMass("D", 99)])  # wrong certificate
        self.assertFalse(check(sc).feasible)


class EventArgumentValidationTests(unittest.TestCase):
    def setUp(self):
        scale = exact_scale()
        tare = Tare("T1", "BOX", mass=100)
        masses = {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)
        p.back("L2", "A")
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        self.sc = scenario([scale], [tare], [chain])

    def test_unknown_box(self):
        from evidence_recon import ModelError
        with self.assertRaises(ModelError):
            evaluate_event(self.sc, "NOPE", "A", "L1", "L2")

    def test_wrong_item(self):
        from evidence_recon import ModelError
        with self.assertRaises(ModelError):
            evaluate_event(self.sc, "BOX", "B", "L1", "L2")

    def test_wrong_direction(self):
        from evidence_recon import ModelError
        with self.assertRaises(ModelError):
            evaluate_event(self.sc, "BOX", "A", "L2", "L1")

    def test_unknown_leg(self):
        from evidence_recon import ModelError
        with self.assertRaises(ModelError):
            evaluate_event(self.sc, "BOX", "A", "L1", "NOPE")


if __name__ == "__main__":
    unittest.main()
