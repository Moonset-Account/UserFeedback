"""Exact arithmetic and input validation."""

from __future__ import annotations

import unittest
from fractions import Fraction

from cabinet_planner import LoadValueError, ScenarioError, format_quantity, parse_scenario
from cabinet_planner.loads import parse_decimal, parse_non_negative

from fixtures import FEEDERS_3x2, SOCKETS_3x2, appliance, feeder, scenario, socket


class DecimalParsing(unittest.TestCase):
    def test_string_is_exact(self):
        self.assertEqual(parse_decimal("1.1"), Fraction(11, 10))
        self.assertEqual(parse_decimal(".5"), Fraction(1, 2))
        self.assertEqual(parse_decimal("-0.25"), Fraction(-1, 4))
        self.assertEqual(parse_decimal(" 7 "), Fraction(7))

    def test_float_uses_shortest_repr(self):
        # 1.1 as a binary float is not 11/10, but its repr is "1.1".
        self.assertEqual(parse_decimal(1.1), Fraction(11, 10))
        self.assertLess(parse_decimal(1.1), Fraction(11000000000000001, 10**16))

    def test_point_one_plus_point_two_is_exactly_point_three(self):
        total = parse_decimal(0.1) + parse_decimal(0.2)
        self.assertEqual(total, parse_decimal("0.3"))
        # The binary float sum is *not* 0.3; the exact sum must be.
        self.assertNotEqual(0.1 + 0.2, 0.3)

    def test_rejects_garbage(self):
        for bad in ("", "abc", "1e3", "nan", "inf", "1.2.3", None, [], {}):
            with self.subTest(bad=bad):
                with self.assertRaises(LoadValueError):
                    parse_decimal(bad)
        with self.assertRaises(LoadValueError):
            parse_decimal(float("nan"))
        with self.assertRaises(LoadValueError):
            parse_decimal(True)

    def test_non_negative_rejects_negative(self):
        with self.assertRaises(LoadValueError):
            parse_non_negative("-0.001")


class Formatting(unittest.TestCase):
    def test_exact_decimal_expansion(self):
        self.assertEqual(format_quantity(Fraction(11, 10)), "1.1")
        self.assertEqual(format_quantity(Fraction(10)), "10")
        self.assertEqual(format_quantity(Fraction(-3, 2)), "-1.5")
        self.assertEqual(format_quantity(Fraction(1, 8)), "0.125")

    def test_non_terminating_is_a_fraction(self):
        self.assertEqual(format_quantity(Fraction(1, 3)), "1/3")
        self.assertEqual(format_quantity(Fraction(2, 7)), "2/7")


class ScenarioValidation(unittest.TestCase):
    def test_good_scenario_parses(self):
        sc = scenario(
            FEEDERS_3x2,
            SOCKETS_3x2,
            [appliance("s", 3, 5, ("A1", "B1"), ("B1", "A1"))],
        )
        self.assertEqual(len(sc.appliances), 1)
        self.assertEqual(sc.appliances[0].run, Fraction(3))

    def test_unknown_feeder(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                [socket("X1", "Z", 0)],
                [appliance("s", 1, 1, ("X1", "X1"), ("X1", "X1"))],
            )

    def test_limit_on_phase_without_socket(self):
        bad = [feeder("A", {0: 10, 1: 10})]
        with self.assertRaises(ScenarioError) as ctx:
            scenario(
                bad,
                [socket("A1", "A", 0)],
                [appliance("s", 1, 1, ("A1", "A1"), ("A1", "A1"))],
            )
        self.assertIn("phase", str(ctx.exception))

    def test_surge_below_run_rejected(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                SOCKETS_3x2,
                [appliance("s", 5, 4, ("A1", "B1"), ("A1", "B1"))],
            )

    def test_main_equals_standby_rejected(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                SOCKETS_3x2,
                [appliance("s", 1, 2, ("A1", "A1"), ("B1", "B1"))],
            )

    def test_allowed_must_contain_start_and_target(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                SOCKETS_3x2,
                [appliance("s", 1, 2, ("A1", "B1"), ("C1", "B1"), allowed=["A1", "B1"])],
            )

    def test_duplicate_appliance_name_rejected(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                SOCKETS_3x2,
                [
                    appliance("s", 1, 2, ("A1", "B1"), ("B1", "A1")),
                    appliance("s", 1, 2, ("A2", "B2"), ("B2", "A2")),
                ],
            )

    def test_unknown_allowed_socket(self):
        with self.assertRaises(ScenarioError):
            scenario(
                FEEDERS_3x2,
                SOCKETS_3x2,
                [
                    appliance(
                        "s", 1, 2, ("A1", "B1"), ("B1", "A1"), allowed=["A1", "B1", "Z9"]
                    )
                ],
            )

    def test_empty_appliances_rejected(self):
        with self.assertRaises(ScenarioError):
            parse_scenario({"feeders": FEEDERS_3x2, "sockets": SOCKETS_3x2, "appliances": []})


if __name__ == "__main__":
    unittest.main()
