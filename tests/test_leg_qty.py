"""Leg-stated quantities (``Leg.qty``) must act as exact constraints."""

import unittest

from evidence_recon import ModelError, Scale, Tare, check, evaluate_event
from evidence_recon.build import build_model

from helpers import BoxPlan, exact_scale, scenario


class StatedQuantityTests(unittest.TestCase):
    def _box(self, qty_a=30, offset=0):
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30, "B": 40}
        from evidence_recon import Leg
        p = BoxPlan("BOX", "S1", tare, initial_members=("A", "B"))
        p.weigh("W0", scale, masses)
        p.legs.append(Leg("L1", "A", "OUT", qty=qty_a))
        p.weigh("W1", scale, masses)
        p.legs.append(Leg("L2", "A", "IN", qty=qty_a))
        p.weigh("W2", scale, masses, offset=offset)
        chain, _ = p.build()
        return scenario([scale], [tare], [chain])

    def test_stated_qty_pins_mass(self):
        sc = self._box()
        self.assertTrue(check(sc).feasible)
        v = evaluate_event(sc, "BOX", "A", "L1", "L2")
        self.assertEqual(v.status, "IMPOSSIBLE")

    def test_stated_qty_contradicting_records_is_infeasible(self):
        # W2 says A weighs 30 but its hand-over states 35: inconsistent.
        sc = self._box(qty_a=35)
        self.assertFalse(check(sc).feasible)

    def test_two_different_stated_quantities_rejected(self):
        from evidence_recon import Leg
        tare = Tare("T1", "BOX", mass=100)
        scale = exact_scale()
        masses = {"A": 30}
        p = BoxPlan("BOX", "S1", tare, initial_members=("A",))
        p.weigh("W0", scale, masses)
        p.legs.append(Leg("L1", "A", "OUT", qty=30))
        p.weigh("W1", scale, masses)
        p.legs.append(Leg("L2", "A", "IN", qty=31))
        p.weigh("W2", scale, masses)
        chain, _ = p.build()
        sc = scenario([scale], [tare], [chain])
        with self.assertRaises(ModelError):
            build_model(sc)


if __name__ == "__main__":
    unittest.main()
