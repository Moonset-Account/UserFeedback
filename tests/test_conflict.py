"""Conflict detection: each reading is fine alone, together they fail."""

import unittest

from evidence_recon import IN, OUT, Scale, Tare, check, evaluate_event

from helpers import BoxPlan, exact_scale, scenario


class ConflictAttributionTests(unittest.TestCase):
    def test_two_records_conflict_is_isolated_as_core(self):
        # Box with A and B. W0 says A+B=70. W2 (after A leaves and returns)
        # says A+B=100: no assignment keeps both item masses fixed.
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40}
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.out("L1", "A")
        p.weigh("W1", scale, masses)      # consistent, B alone
        p.back("L2", "A")
        p.weigh("W2", scale, masses, offset=30)  # A+B now reads 30 heavier
        chain, _ = p.build()
        rep = check(scenario([scale], [tare], [chain]))
        self.assertFalse(rep.feasible)
        self.assertIn("W0", rep.minimal_core)
        self.assertIn("W2", rep.minimal_core)
        self.assertNotIn("W1", rep.minimal_core)
        # The hand-over legs bracketed by the conflicting records are named.
        self.assertIn("L1", rep.implicated_legs)
        self.assertIn("L2", rep.implicated_legs)
        self.assertTrue(rep.core_individually_explainable)
        # W0 and W2 are marked as the records that must be removed.
        self.assertIn("W0", rep.triggered_records)
        self.assertIn("W2", rep.triggered_records)

    def test_individually_explainable_flag(self):
        # Each weighing admits *some* mass assignment on its own.
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, {"A": 30, "B": 40})
        p.out("L1", "A")
        p.weigh("W1", scale, {"A": 30, "B": 40})
        p.back("L2", "A")
        p.weigh("W2", scale, {"A": 30, "B": 40}, offset=500)
        chain, _ = p.build()
        rep = check(scenario([scale], [tare], [chain]))
        self.assertFalse(rep.feasible)
        self.assertTrue(rep.core_individually_explainable)

    def test_three_record_conflict_core(self):
        # A genuine 3-record core across three boxes sharing items X, Y, Z:
        #   W1: X+Y=10   W2: X+Z=12   W3: Y+Z=36
        # No pair conflicts (any two pin two items, the third stays free and
        # non-negative); all three force X=(10+12-36)/2 = -7 < 0 -> infeasible.
        scale = exact_scale()
        t1 = Tare("T1", "BOX1", mass=0)
        t2 = Tare("T2", "BOX2", mass=0)
        t3 = Tare("T3", "BOX3", mass=0)
        p1 = BoxPlan("BOX1", "S1", t1, initial_members=("X", "Y"))
        p1.weigh("W1", scale, {"X": 4, "Y": 6})
        p2 = BoxPlan("BOX2", "S2", t2, initial_members=("X", "Z"))
        p2.weigh("W2", scale, {"X": 4, "Z": 8})
        p3 = BoxPlan("BOX3", "S3", t3, initial_members=("Y", "Z"))
        p3.weigh("W3", scale, {"Y": 6, "Z": 8}, offset=22)  # Y+Z reads 36
        c1, _ = p1.build()
        c2, _ = p2.build()
        c3, _ = p3.build()
        rep = check(scenario([scale], [t1, t2, t3], [c1, c2, c3]))
        self.assertFalse(rep.feasible)
        self.assertEqual(set(rep.minimal_core), {"W1", "W2", "W3"})
        self.assertTrue(rep.core_individually_explainable)

    def test_feasible_report_is_clean(self):
        tare = Tare("T1", "BOX", mass=10)
        scale = exact_scale()
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A",))
        p.weigh("W0", scale, {"A": 10})
        p.out("L1", "A")
        p.weigh("W1", scale, {"A": 10})
        p.back("L2", "A")
        p.weigh("W2", scale, {"A": 10})
        chain, _ = p.build()
        rep = check(scenario([scale], [tare], [chain]))
        self.assertTrue(rep.feasible)
        self.assertEqual(rep.minimal_core, [])
        self.assertEqual(rep.to_dict()["feasible"], True)

    def test_unrelated_records_not_implicated(self):
        # Two boxes; conflict is entirely inside BOX1, BOX2 is clean.
        tare1 = Tare("T1", "BOX1", mass=100)
        tare2 = Tare("T2", "BOX2", mass=50)
        scale = exact_scale()
        p1 = BoxPlan("BOX1", "S1", tare1, initial_members=("A",))
        p1.weigh("A0", scale, {"A": 10})
        p1.out("L1", "A")
        p1.weigh("A1", scale, {"A": 10})
        p1.back("L2", "A")
        p1.weigh("A2", scale, {"A": 10}, offset=99)
        c1, _ = p1.build()
        p2 = BoxPlan("BOX2", "S2", tare2, initial_members=("Z",))
        p2.weigh("B0", scale, {"Z": 20})
        p2.out("M1", "Z")
        p2.weigh("B1", scale, {"Z": 20})
        p2.back("M2", "Z")
        p2.weigh("B2", scale, {"Z": 20})
        c2, _ = p2.build()
        rep = check(scenario([scale], [tare1, tare2], [c1, c2]))
        self.assertFalse(rep.feasible)
        self.assertTrue(set(rep.minimal_core) <= {"A0", "A1", "A2"})
        self.assertNotIn("M1", rep.implicated_legs)


class EventOnInconsistentSetTests(unittest.TestCase):
    def test_event_reports_infeasible_when_nothing_reconciles(self):
        tare = Tare("T1", "BOX", mass=0)
        scale = exact_scale()
        # Two independent contradictions that no single item change fixes.
        p = BoxPlan("BOX", "SEAL1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, {"A": 10, "B": 20})
        p.out("L1", "A")
        p.weigh("W1", scale, {"A": 10, "B": 20}, offset=500)
        p.back("L2", "A")
        p.weigh("W2", scale, {"A": 10, "B": 20}, offset=900)
        chain, _ = p.build()
        v = evaluate_event(scenario([scale], [tare], [chain]),
                           "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, "INFEASIBLE")
        self.assertFalse(v.feasible)


if __name__ == "__main__":
    unittest.main()
