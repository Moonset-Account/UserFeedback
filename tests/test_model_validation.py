"""Input validation and public construction API tests."""

import unittest
from fractions import Fraction

from demand_scheduler import (
    BatterySpec,
    Scenario,
    ValidationError,
    make_notice,
    make_problem,
)


def good_battery():
    return BatterySpec(8, 2, 3, 4)


class TestValidation(unittest.TestCase):
    def test_length_mismatch_rejected(self):
        with self.assertRaises(ValidationError):
            make_problem(
                loads=[1, 2, 3], prices=[1, 2], battery=good_battery(),
                scenarios=[Scenario("s")], pre_draws=[0, 0], demand_price=1,
            )

    def test_empty_loads_rejected(self):
        with self.assertRaises(ValidationError):
            make_problem(loads=[], prices=[], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0, 0],
                         demand_price=1)

    def test_pre_draws_must_be_two(self):
        with self.assertRaises(ValidationError):
            make_problem(loads=[1, 2], prices=[1, 1], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0],
                         demand_price=1)
        with self.assertRaises(ValidationError):
            make_problem(loads=[1, 2], prices=[1, 1], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0, 0, 0],
                         demand_price=1)

    def test_duplicate_scenario_ids_rejected(self):
        with self.assertRaises(ValidationError):
            make_problem(
                loads=[1, 2], prices=[1, 1], battery=good_battery(),
                scenarios=[Scenario("x"), Scenario("x")],
                pre_draws=[0, 0], demand_price=1,
            )

    def test_notice_segment_out_of_range_rejected(self):
        n = make_notice("n", arrive_at=0, start=2, end=3, grid_cap=1)
        with self.assertRaises(ValidationError):
            make_problem(
                loads=[1, 2], prices=[1, 1], battery=good_battery(),
                scenarios=[Scenario("s", notices=(n,))],
                pre_draws=[0, 0], demand_price=1,
            )

    def test_negative_values_rejected(self):
        with self.assertRaises(ValidationError):
            make_problem(loads=[1, -2], prices=[1, 1], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0, 0],
                         demand_price=1)
        with self.assertRaises(ValidationError):
            make_problem(loads=[1, 2], prices=[1, -1], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0, 0],
                         demand_price=1)
        with self.assertRaises(ValidationError):
            make_problem(loads=[1, 2], prices=[1, 1], battery=good_battery(),
                         scenarios=[Scenario("s")], pre_draws=[0, -1],
                         demand_price=1)
        with self.assertRaises(ValidationError):
            make_notice("n", arrive_at=0, start=0, end=1, grid_cap=-2)

    def test_battery_spec_bounds(self):
        with self.assertRaises(ValidationError):
            BatterySpec(0, 0, 1, 1)
        with self.assertRaises(ValidationError):
            BatterySpec(4, 5, 1, 1)
        with self.assertRaises(ValidationError):
            BatterySpec(4, 0, -1, 1)
        with self.assertRaises(ValidationError):
            BatterySpec(4, 0, 1, 1, charge_efficiency=0)
        with self.assertRaises(ValidationError):
            BatterySpec(4, 0, 1, 1, discharge_efficiency=1.2)

    def test_decimal_inputs_are_exact_fractions(self):
        p = make_problem(
            loads=["0.1", "0.2"], prices=["0.30", "0.30"],
            battery=BatterySpec(2, 0, 1, 1, charge_efficiency="0.95",
                                discharge_efficiency="0.95"),
            scenarios=[Scenario("s")], pre_draws=["0.1", "0.2"],
            demand_price="0.7", segment_hours="0.5",
        )
        self.assertEqual(p.loads[0], Fraction(1, 10))
        self.assertEqual(p.battery.charge_efficiency, Fraction(19, 20))
        self.assertEqual(p.segment_hours, Fraction(1, 2))
        # demand_rate = demand_price / segment_hours = 0.7 / 0.5 = 7/5.
        self.assertEqual(p.demand_rate, Fraction(7, 5))

    def test_battery_from_kwh_conversion(self):
        bat = BatterySpec.from_kwh(
            capacity_kwh=100, initial_soc_kwh=40,
            charge_rate_kw=20, discharge_rate_kw=30,
            segment_hours=1, soc_step_kwh=10,
            charge_efficiency=0.95, discharge_efficiency=0.95,
        )
        self.assertEqual(bat.capacity_steps, 10)
        self.assertEqual(bat.initial_soc, 4)
        self.assertEqual(bat.charge_rate_steps, 2)
        self.assertEqual(bat.discharge_rate_steps, 3)
        self.assertEqual(bat.soc_step_kwh, Fraction(10))


if __name__ == "__main__":
    unittest.main()
