import unittest
from fractions import Fraction

from config_preflight.errors import UnitError
from config_preflight.units import UnitRegistry, parse_rational


class UnitConversionTests(unittest.TestCase):
    def test_time_units_are_exact(self):
        registry = UnitRegistry()
        self.assertEqual(registry.convert("1", "ns", "s"), Fraction(1, 1_000_000_000))
        self.assertEqual(registry.convert("1", "us", "ms"), Fraction(1, 1_000))
        self.assertEqual(registry.convert("500", "ms", "s"), Fraction(1, 2))
        self.assertEqual(registry.convert("1", "s", "ms"), 1000)
        self.assertEqual(registry.convert("1", "min", "ms"), 60_000)
        self.assertEqual(registry.convert("1", "h", "min"), 60)
        self.assertEqual(registry.convert("1", "day", "h"), 24)

    def test_count_aliases_share_count_dimension(self):
        registry = UnitRegistry()
        for source, target in [("thread", "item"), ("threads", "items"), ("connection", "request")]:
            self.assertEqual(registry.convert("12", source, target), 12)

    def test_percent_is_exact_dimensionless(self):
        registry = UnitRegistry()
        self.assertEqual(registry.convert("25", "percent", "1"), Fraction(1, 4))
        self.assertEqual(registry.convert("1/2", "1", "percent"), 50)

    def test_incompatible_dimensions_raise(self):
        registry = UnitRegistry()
        with self.assertRaises(UnitError):
            registry.convert("1", "ms", "thread")
        with self.assertRaises(UnitError):
            registry.to_base("1", "not-a-real-unit")

    def test_custom_unit_factors(self):
        registry = UnitRegistry(
            {"my_tick": {"dimension": "duration", "factor": "1/8", "aliases": ["tick"]}}
        )
        self.assertEqual(registry.to_base("3", "tick"), Fraction(3, 8))
        self.assertEqual(registry.from_base(Fraction(1, 2), "my_tick"), 4)

    def test_parse_rational_avoids_float_noise(self):
        self.assertEqual(parse_rational("0.1"), Fraction(1, 10))
        self.assertEqual(parse_rational(0.1), Fraction(1, 10))
        self.assertEqual(parse_rational("3/7"), Fraction(3, 7))
        self.assertEqual(parse_rational(2), Fraction(2))
        self.assertEqual(parse_rational(Fraction(1, 3)), Fraction(1, 3))
        with self.assertRaises(ValueError):
            parse_rational("not rational")


if __name__ == "__main__":
    unittest.main()
