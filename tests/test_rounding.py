"""Tests for rounding policies and exact inverse windows."""

import unittest

from forensic_ts.rounding import RoundingMode, RoundingSpec


class TestRoundingForward(unittest.TestCase):
    def test_exact_identity(self):
        spec = RoundingSpec(RoundingMode.EXACT, 1)
        for u in (-123, -1, 0, 1, 1234567890):
            self.assertEqual(spec.round_value(u), u)

    def test_floor_positive_and_negative_grid(self):
        spec = RoundingSpec(RoundingMode.FLOOR, 2)
        self.assertEqual(spec.round_value(100), 100)
        self.assertEqual(spec.round_value(101), 100)   # bucket upper edge
        self.assertEqual(spec.round_value(102), 102)   # next bucket edge
        self.assertEqual(spec.round_value(103), 102)
        # Python floor division keeps negative timestamps on the grid too.
        self.assertEqual(spec.round_value(-1), -2)
        self.assertEqual(spec.round_value(-2), -2)
        self.assertEqual(spec.round_value(-3), -4)

    def test_ceil_positive_and_negative(self):
        spec = RoundingSpec(RoundingMode.CEIL, 2)
        self.assertEqual(spec.round_value(100), 100)
        self.assertEqual(spec.round_value(101), 102)
        self.assertEqual(spec.round_value(102), 102)
        self.assertEqual(spec.round_value(-1), 0)
        self.assertEqual(spec.round_value(-2), -2)
        self.assertEqual(spec.round_value(-3), -2)

    def test_round_half_up_ties(self):
        spec = RoundingSpec(RoundingMode.ROUND, 4)
        # Grid multiples of 4: ties at offset +2 round up (half up).
        self.assertEqual(spec.round_value(0), 0)
        self.assertEqual(spec.round_value(1), 0)
        self.assertEqual(spec.round_value(2), 4)
        self.assertEqual(spec.round_value(3), 4)
        self.assertEqual(spec.round_value(-2), 0)   # -0.5 -> 0 (toward +inf)
        self.assertEqual(spec.round_value(-3), -4)
        spec2 = RoundingSpec(RoundingMode.ROUND, 2)
        self.assertEqual(spec2.round_value(1), 2)
        self.assertEqual(spec2.round_value(-1), 0)

    def test_granularity_one_all_modes_identity(self):
        for mode in RoundingMode:
            spec = RoundingSpec(mode, 1)
            for u in (-5, 0, 5):
                self.assertEqual(spec.round_value(u), u, mode)

    def test_invalid_construction(self):
        with self.assertRaises(ValueError):
            RoundingSpec(RoundingMode.FLOOR, 0)
        with self.assertRaises(TypeError):
            RoundingSpec(RoundingMode.FLOOR, 1.5)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            RoundingSpec("bogus", 2)  # type: ignore[arg-type]


class TestInverseWindows(unittest.TestCase):
    def test_exact_window_is_point(self):
        self.assertEqual(RoundingSpec(RoundingMode.EXACT).inverse_window(42), (42, 42))

    def test_floor_window_covers_bucket_inclusively(self):
        spec = RoundingSpec(RoundingMode.FLOOR, 10)
        self.assertEqual(spec.inverse_window(100), (100, 109))
        self.assertEqual(spec.inverse_window(0), (0, 9))
        self.assertEqual(spec.inverse_window(-10), (-10, -1))

    def test_ceil_window(self):
        spec = RoundingSpec(RoundingMode.CEIL, 10)
        self.assertEqual(spec.inverse_window(100), (91, 100))
        self.assertEqual(spec.inverse_window(0), (-9, 0))

    def test_round_window(self):
        spec = RoundingSpec(RoundingMode.ROUND, 4)
        self.assertEqual(spec.inverse_window(0), (-2, 1))
        self.assertEqual(spec.inverse_window(4), (2, 5))
        spec2 = RoundingSpec(RoundingMode.ROUND, 3)
        self.assertEqual(spec2.inverse_window(0), (-1, 1))

    def test_non_grid_observed_value_has_no_window(self):
        self.assertIsNone(RoundingSpec(RoundingMode.FLOOR, 2).inverse_window(101))
        self.assertIsNone(RoundingSpec(RoundingMode.CEIL, 10).inverse_window(105))
        self.assertIsNone(RoundingSpec(RoundingMode.ROUND, 4).inverse_window(1))

    def test_window_matches_forward_rounding_for_every_integer(self):
        """Every integer in the inverse window must round back to the observation."""
        for mode, g, obs in [
            (RoundingMode.FLOOR, 2, 100),
            (RoundingMode.FLOOR, 10, 1000),
            (RoundingMode.CEIL, 2, 102),
            (RoundingMode.CEIL, 10, 1100),
            (RoundingMode.ROUND, 4, 100),
            (RoundingMode.ROUND, 3, 999),
            (RoundingMode.FLOOR, 2, -10),
            (RoundingMode.ROUND, 4, -8),
        ]:
            spec = RoundingSpec(mode, g)
            window = spec.inverse_window(obs)
            self.assertIsNotNone(window, (mode, g, obs))
            L, U = window
            for u in range(L, U + 1):
                self.assertEqual(
                    spec.round_value(u), obs,
                    f"{mode} g={g} obs={obs} u={u} -> {spec.round_value(u)}",
                )
            # Just outside the window must not reproduce the observation.
            self.assertNotEqual(spec.round_value(L - 1), obs)
            self.assertNotEqual(spec.round_value(U + 1), obs)

    def test_slack(self):
        self.assertEqual(RoundingSpec(RoundingMode.FLOOR, 2).slack_seconds(), 1)
        self.assertEqual(RoundingSpec(RoundingMode.EXACT, 1).slack_seconds(), 0)
        self.assertEqual(RoundingSpec(RoundingMode.ROUND, 10).slack_seconds(), 9)


if __name__ == "__main__":
    unittest.main()
