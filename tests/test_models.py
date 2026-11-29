"""Model validation: malformed records must be rejected at construction."""

import unittest

from evidence_recon import (
    Chain, KnownItemMass, Leg, ModelError, Scale, Scenario, Tare, Weighing,
)
from evidence_recon.models import IN, OUT


class ScaleValidationTests(unittest.TestCase):
    def test_precision_must_be_positive(self):
        with self.assertRaises(ModelError):
            Scale("S", ((0, 0),), 0)

    def test_precision_must_be_int(self):
        with self.assertRaises(ModelError):
            Scale("S", ((0, 0),), 1.5)  # type: ignore[arg-type]

    def test_empty_bounds_rejected(self):
        with self.assertRaises(ModelError):
            Scale("S", (), 1)

    def test_inverted_interval_rejected(self):
        with self.assertRaises(ModelError):
            Scale("S", ((5, 1),), 1)

    def test_duplicate_interval_rejected(self):
        with self.assertRaises(ModelError):
            Scale("S", ((0, 2), (0, 2)), 1)

    def test_non_convex_bounds_allowed(self):
        s = Scale("S", ((-1, 1), (8, 12)), 1)
        self.assertTrue(s.allows(0))
        self.assertFalse(s.allows(4))
        self.assertTrue(s.allows(10))

    def test_residual_bounds(self):
        self.assertEqual(Scale("S", ((0, 0),), 1).residual_bounds, (0, 0))
        self.assertEqual(Scale("S", ((0, 0),), 4).residual_bounds, (-2, 2))

    def test_nearest_bias_respects_gaps(self):
        s = Scale("S", ((-1, 1), (8, 12)), 1)
        self.assertEqual(s.nearest_bias(0), 0)
        self.assertEqual(s.nearest_bias(5), 8)   # 8 is distance 3, 1 is distance 4
        self.assertEqual(s.nearest_bias(9), 9)
        self.assertEqual(s.nearest_bias(-4), -1)  # -1 is nearer than 8


class TareValidationTests(unittest.TestCase):
    def test_negative_mass_rejected(self):
        with self.assertRaises(ModelError):
            Tare("T", "B", mass=-1)

    def test_tolerance_without_mass_rejected(self):
        with self.assertRaises(ModelError):
            Tare("T", "B", mass=None, tolerance=3)

    def test_unknown_tare_allowed(self):
        t = Tare("T", "B")
        self.assertIsNone(t.mass)


class WeighingValidationTests(unittest.TestCase):
    def test_negative_reading_rejected(self):
        with self.assertRaises(ModelError):
            Weighing("W", "B", "SEAL", "T", "S", -5)

    def test_empty_field_rejected(self):
        with self.assertRaises(ModelError):
            Weighing("W", "B", "", "T", "S", 100)


class LegValidationTests(unittest.TestCase):
    def test_bad_direction_rejected(self):
        with self.assertRaises(ModelError):
            Leg("L", "I", "SIDEWAYS")

    def test_negative_qty_rejected(self):
        with self.assertRaises(ModelError):
            Leg("L", "I", OUT, qty=-3)


class ChainValidationTests(unittest.TestCase):
    def _w(self, rid="W0", count_box="BOX", seal="SEAL"):
        return Weighing(rid, count_box, seal, "T", "S", 100)

    def test_out_of_absent_item_rejected(self):
        with self.assertRaises(ModelError):
            Chain("BOX", "SEAL", legs=(Leg("L", "A", OUT),),
                  initial_members=())

    def test_double_in_rejected(self):
        with self.assertRaises(ModelError):
            Chain("BOX", "SEAL", legs=(Leg("L", "A", IN),),
                  initial_members=("A",))

    def test_boundary_count_out_of_range(self):
        with self.assertRaises(ModelError):
            Chain("BOX", "SEAL", legs=(),
                  boundaries=((1, self._w()),))

    def test_boundaries_must_be_ordered(self):
        with self.assertRaises(ModelError):
            Chain("BOX", "SEAL",
                  legs=(Leg("L1", "A", OUT), Leg("L2", "A", IN)),
                  boundaries=((2, self._w("W2")), (0, self._w("W0"))))

    def test_weighing_box_mismatch_rejected(self):
        with self.assertRaises(ModelError):
            Chain("BOX", "SEAL", legs=(),
                  boundaries=((0, self._w("W0", count_box="OTHER")),))

    def test_contents_at(self):
        ch = Chain("BOX", "SEAL",
                   legs=(Leg("L1", "A", OUT), Leg("L2", "A", IN)),
                   initial_members=("A", "B"))
        self.assertEqual(ch.contents_at(0), frozenset({"A", "B"}))
        self.assertEqual(ch.contents_at(1), frozenset({"B"}))
        self.assertEqual(ch.contents_at(2), frozenset({"A", "B"}))


class ScenarioValidationTests(unittest.TestCase):
    def test_unknown_scale_in_weighing_rejected(self):
        w = Weighing("W", "BOX", "SEAL", "T", "NOPE", 100)
        ch = Chain("BOX", "SEAL", boundaries=((0, w),))
        with self.assertRaises(ModelError):
            Scenario(scales=(Scale("S"),), tares=(Tare("T", "BOX", mass=0),),
                     chains=(ch,))

    def test_unknown_tare_rejected(self):
        w = Weighing("W", "BOX", "SEAL", "NOPE", "S", 100)
        ch = Chain("BOX", "SEAL", boundaries=((0, w),))
        with self.assertRaises(ModelError):
            Scenario(scales=(Scale("S"),), tares=(), chains=(ch,))

    def test_tare_box_mismatch_rejected(self):
        w = Weighing("W", "BOX", "SEAL", "T", "S", 100)
        ch = Chain("BOX", "SEAL", boundaries=((0, w),))
        with self.assertRaises(ModelError):
            Scenario(scales=(Scale("S"),), tares=(Tare("T", "OTHER", mass=0),),
                     chains=(ch,))

    def test_duplicate_record_rejected(self):
        w = Weighing("W", "BOX", "SEAL", "T", "S", 100)
        ch = Chain("BOX", "SEAL", boundaries=((0, w),))
        with self.assertRaises(ModelError):
            Scenario(scales=(Scale("S"),), tares=(Tare("T", "BOX", mass=0),),
                     chains=(ch, ch))


if __name__ == "__main__":
    unittest.main()
