"""Tests for the three-segment demand window and pre-horizon draws."""

import unittest
from fractions import Fraction

from demand_scheduler.demand import demand_charge, demand_peak, window_reports


class TestDemandWindows(unittest.TestCase):
    def test_windows_include_two_pre_start_segments(self):
        # pre_draws are g_{-2}=7 (older), g_{-1}=8 (newer); horizon g0..g2.
        reports = window_reports([10, 11, 12], [7, 8])
        self.assertEqual([r.end_segment for r in reports], [0, 1, 2])
        self.assertEqual(reports[0].indices, (-2, -1, 0))
        self.assertEqual(tuple(map(str, reports[0].values)), ("7", "8", "10"))
        self.assertEqual(reports[0].average, Fraction(25, 3))

        self.assertEqual(reports[1].indices, (-1, 0, 1))
        self.assertEqual(tuple(map(str, reports[1].values)), ("8", "10", "11"))
        self.assertEqual(reports[1].average, Fraction(29, 3))

        self.assertEqual(reports[2].indices, (0, 1, 2))
        self.assertEqual(reports[2].average, Fraction(11))  # (10+11+12)/3

    def test_max_is_taken_over_all_windows_ending_in_horizon(self):
        peak, reports = demand_peak([10, 11, 12], [7, 8])
        self.assertEqual(peak, Fraction(11))
        # The early window (29/3 ~= 9.67) is below the fully in-horizon one.
        self.assertEqual(len(reports), 3)

    def test_first_window_can_be_the_peak_due_to_high_pre_draws(self):
        # High existing draws before the start make the t=0 window binding.
        peak, reports = demand_peak([2, 2, 2], [10, 10])
        self.assertEqual(reports[0].average, Fraction(22, 3))  # (10+10+2)/3
        self.assertEqual(peak, Fraction(22, 3))
        self.assertEqual(reports[1].average, Fraction(14, 3))  # (10+2+2)/3
        self.assertEqual(reports[2].average, Fraction(2))

    def test_short_horizon_one_segment_uses_both_pre_draws(self):
        reports = window_reports([5], [1, 2])
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].indices, (-2, -1, 0))
        self.assertEqual(reports[0].average, Fraction(8, 3))

    def test_horizon_two_segments_sliding(self):
        reports = window_reports([5, 6], [1, 2])
        self.assertEqual([r.indices for r in reports], [(-2, -1, 0), (-1, 0, 1)])
        self.assertEqual(reports[0].average, Fraction(8, 3))
        self.assertEqual(reports[1].average, Fraction(13, 3))  # (pre[-1]=2 + 5 + 6)/3

    def test_demand_charge_is_max_once_with_segment_hours(self):
        # Energy values are kWh per segment; segments are 0.5 h long.
        # Peak mean energy = 11 kWh/segment -> average power = 22 kW.
        charge, peak_mean, _ = demand_charge(
            [10, 11, 12], [7, 8], demand_price=Fraction(100),
            segment_hours=Fraction("0.5"),
        )
        self.assertEqual(peak_mean, Fraction(11))
        self.assertEqual(charge, Fraction(2200))  # 100 * (11 / 0.5)

    def test_demand_charge_default_one_hour(self):
        charge, _, _ = demand_charge([10, 11, 12], [7, 8], demand_price=10)
        self.assertEqual(charge, Fraction(110))  # 10 * 11, billed once


if __name__ == "__main__":
    unittest.main()
