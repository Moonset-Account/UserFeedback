"""Curtailment (no load shedding), maintenance-end SOC floor, notification
boundaries/interleaving, and conversion-loss handling."""

import unittest
from fractions import Fraction

from demand_scheduler import (
    BatterySpec,
    InfeasibleError,
    Scenario,
    make_notice,
    make_problem,
    solve,
    grid_draw_for_u,
)


class TestCurtailmentFeasibility(unittest.TestCase):
    def test_precharged_battery_serves_tight_curtailment_without_shedding(self):
        # T=6; a tight cut on segments 3..5 (load 10, cap 5, eta_d=0.95)
        # forces u<=-6 in every cut segment (6*0.95=5.7 delivered -> g=4.3).
        # Three cut segments need 18 stored steps; with soc0=6 and charge rate
        # 4 over t0..t2 the battery can reach exactly 18 -> the feasible
        # trajectory is uniquely [+4,+4,+4,-6,-6,-6] and ends empty.
        bat = BatterySpec(
            capacity_steps=20, initial_soc=6,
            charge_rate_steps=4, discharge_rate_steps=7,
            charge_efficiency="0.95", discharge_efficiency="0.95",
        )
        notice = make_notice("CUT", arrive_at=2, start=3, end=5, grid_cap=5)
        p = make_problem(
            loads=[4, 4, 5, 10, 10, 10],
            prices=["0.3", "0.3", "0.6", "1.0", "1.0", "1.0"],
            battery=bat,
            scenarios=[Scenario("cut", kind="curtailment", notices=(notice,))],
            pre_draws=[3, 3],
            demand_price="5",
        )
        sol = solve(p)
        r = sol.scenario_results["cut"]
        self.assertTrue(r.feasible, r.violations)
        self.assertEqual([tr.action_u for tr in r.traces],
                         [4, 4, 4, -6, -6, -6])
        self.assertEqual(r.soc_at_end, [10, 14, 18, 12, 6, 0])
        for tr in r.traces:
            self.assertGreaterEqual(tr.soc_end, 0)
            self.assertLessEqual(tr.soc_end, 20)
            if tr.t in (3, 4, 5):
                self.assertIsNotNone(tr.scenario_cap)
                self.assertLessEqual(tr.grid_draw, tr.scenario_cap)
                # No load shedding identity: grid + battery-delivered == load
                # on discharge segments (grid draw is the residual).
                if tr.action_u < 0:
                    delivered = Fraction(-tr.action_u) * bat.soc_step_kwh * bat.discharge_efficiency
                    self.assertEqual(tr.grid_draw + delivered, p.loads[tr.t])
        # Cut-segment grid draw is exactly 10 - 6*0.95 = 4.3.
        for t in (3, 4, 5):
            self.assertEqual(r.grid_draws[t], Fraction(43, 10))

    def test_impossible_curtailment_raises_infeasible(self):
        # No discharge capability and a cap below load -> no executable policy.
        bat = BatterySpec(capacity_steps=5, initial_soc=0,
                          charge_rate_steps=0, discharge_rate_steps=0)
        notice = make_notice("CUT", arrive_at=0, start=1, end=2, grid_cap=0)
        p = make_problem(
            loads=[5, 8, 8], prices=[1, 1, 1], battery=bat,
            scenarios=[Scenario("cut", notices=(notice,))],
            pre_draws=[0, 0], demand_price=0,
        )
        with self.assertRaises(InfeasibleError):
            solve(p)

    def test_cap_tighter_than_max_discharge_is_infeasible(self):
        # load 10, cap 2, discharge rate 2 with eta=1 -> minimum grid draw 8.
        bat = BatterySpec(capacity_steps=10, initial_soc=10,
                          charge_rate_steps=2, discharge_rate_steps=2)
        notice = make_notice("CUT", arrive_at=0, start=0, end=0, grid_cap=2)
        p = make_problem(
            loads=[10], prices=[1], battery=bat,
            scenarios=[Scenario("cut", notices=(notice,))],
            pre_draws=[0, 0], demand_price=0,
        )
        with self.assertRaises(InfeasibleError):
            solve(p)


class TestMaintenanceFloor(unittest.TestCase):
    def test_normal_scenario_respects_minimum_soc_at_maintenance_end(self):
        bat = BatterySpec(capacity_steps=10, initial_soc=6,
                          charge_rate_steps=2, discharge_rate_steps=4)
        p = make_problem(
            loads=[5, 5, 5, 8, 8],
            prices=["0.3", "0.3", "0.3", "1.0", "1.0"],
            battery=bat,
            scenarios=[Scenario("normal", kind="normal")],
            pre_draws=[4, 4], demand_price="4",
            maintenance_end=2, maintenance_min_soc=9,
        )
        sol = solve(p)
        r = sol.scenario_results["normal"]
        self.assertTrue(r.feasible, r.violations)
        # Maintenance ends after segment 2: SOC there must be >= 9.
        self.assertGreaterEqual(r.soc_at_end[2], 9)
        floor_trace = r.traces[2]
        self.assertEqual(floor_trace.floor_required, 9)

    def test_maintenance_floor_that_cannot_be_met_is_infeasible(self):
        bat = BatterySpec(capacity_steps=10, initial_soc=0,
                          charge_rate_steps=1, discharge_rate_steps=2)
        p = make_problem(
            loads=[5, 5, 5, 8], prices=[1, 1, 1, 1], battery=bat,
            scenarios=[Scenario("normal", kind="normal")],
            pre_draws=[0, 0], demand_price=0,
            maintenance_end=2, maintenance_min_soc=5,  # max SOC after t2 = 3
        )
        with self.assertRaises(InfeasibleError):
            solve(p)

    def test_floor_on_shared_node_binds_all_grouped_scenarios(self):
        # Normal and a curtailment world share the node at maintenance end t=2
        # (curtailment notice only arrives at boundary 3); the shared action must
        # clear the floor for both.
        bat = BatterySpec(capacity_steps=12, initial_soc=5,
                          charge_rate_steps=3, discharge_rate_steps=5)
        notice = make_notice("CUT", arrive_at=3, start=4, end=5, grid_cap=5)
        p = make_problem(
            loads=[5, 5, 5, 8, 10, 10],
            prices=["0.3", "0.3", "0.3", "0.8", "1.0", "1.0"],
            battery=bat,
            scenarios=[
                Scenario("normal", kind="normal"),
                Scenario("cut", kind="curtailment", notices=(notice,)),
            ],
            pre_draws=[5, 5], demand_price="5",
            maintenance_end=2, maintenance_min_soc=8,
        )
        sol = solve(p)
        for sid in ("normal", "cut"):
            r = sol.scenario_results[sid]
            self.assertTrue(r.feasible, r.violations)
            self.assertGreaterEqual(r.soc_at_end[2], 8)
        # At t=2 both scenarios are still in the same node.
        self.assertEqual(sol.tree.node_at[2][0], sol.tree.node_at[2][1])


class TestBoundaryAndInterleaving(unittest.TestCase):
    def test_notice_on_last_boundary_covers_last_segment_window(self):
        bat = BatterySpec(capacity_steps=8, initial_soc=4,
                          charge_rate_steps=2, discharge_rate_steps=4)
        notice = make_notice("LAST", arrive_at=3, start=3, end=3, grid_cap=6)
        p = make_problem(
            loads=[6, 6, 6, 10],
            prices=[0.3, 0.3, 0.8, 1.2], battery=bat,
            scenarios=[Scenario("last", notices=(notice,))],
            pre_draws=[6, 6], demand_price="5",
        )
        sol = solve(p)
        r = sol.scenario_results["last"]
        self.assertTrue(r.feasible, r.violations)
        last = r.traces[3]
        self.assertLessEqual(last.grid_draw, Fraction(6))
        # The final window ending at t=3 includes g1,g2,g3 and is counted.
        self.assertEqual(last.window_average,
                         sum(r.grid_draws[1:4], Fraction(0)) / 3)

    def test_two_notices_same_boundary_different_caps_branch(self):
        bat = BatterySpec(capacity_steps=10, initial_soc=5,
                          charge_rate_steps=3, discharge_rate_steps=5)
        na = make_notice("A", arrive_at=2, start=3, end=4, grid_cap=5)
        nb = make_notice("B", arrive_at=2, start=3, end=4, grid_cap=8)
        p = make_problem(
            loads=[6, 6, 8, 10, 10],
            prices=[0.3, 0.3, 0.8, 1.0, 1.0], battery=bat,
            scenarios=[
                Scenario("A", notices=(na,)),
                Scenario("B", notices=(nb,)),
            ],
            pre_draws=[6, 6], demand_price="5",
        )
        sol = solve(p)
        self.assertTrue(all(r.feasible for r in sol.scenario_results.values()))
        # At t=2 the signatures differ (cap content) -> two nodes; t=0,1 shared.
        self.assertEqual(sol.tree.node_at[0][0], sol.tree.node_at[0][1])
        self.assertNotEqual(sol.tree.node_at[2][0], sol.tree.node_at[2][1])
        # The tight-cap world's draws in the cut are <= its cap.
        ra = sol.scenario_results["A"]
        for t in (3, 4):
            self.assertLessEqual(ra.traces[t].grid_draw, Fraction(5))

    def test_overlapping_notices_take_tightest_cap(self):
        bat = BatterySpec(capacity_steps=10, initial_soc=6,
                          charge_rate_steps=3, discharge_rate_steps=5)
        n1 = make_notice("N1", arrive_at=0, start=1, end=3, grid_cap=8)
        n2 = make_notice("N2", arrive_at=1, start=2, end=2, grid_cap=5)
        p = make_problem(
            loads=[6, 9, 10, 9],
            prices=[0.3, 0.8, 1.0, 1.0], battery=bat,
            scenarios=[Scenario("overlap", notices=(n1, n2))],
            pre_draws=[5, 5], demand_price="5",
        )
        sol = solve(p)
        r = sol.scenario_results["overlap"]
        self.assertTrue(r.feasible, r.violations)
        # At t=2 both notices active -> personal cap is the min = 5; with
        # load 10 and discharge rate 5 the action u=-5 gives g=5 exactly.
        self.assertEqual(r.traces[2].scenario_cap, Fraction(5))
        self.assertLessEqual(r.traces[2].grid_draw, Fraction(5))
        # At t=1 only N1 active -> cap 8.
        self.assertEqual(r.traces[1].scenario_cap, Fraction(8))


class TestConversionLosses(unittest.TestCase):
    def test_grid_balance_with_efficiencies(self):
        bat = BatterySpec(
            capacity_steps=10, initial_soc=0,
            charge_rate_steps=5, discharge_rate_steps=5,
            soc_step_kwh=2,
            charge_efficiency=Fraction(4, 5),   # 0.8
            discharge_efficiency=Fraction(9, 10),  # 0.9
        )
        # Charging u=2 steps -> stored +2*2=4 kWh; grid energy = 4/0.8 = 5.
        g_charge = grid_draw_for_u(Fraction(10), bat, 2)
        self.assertEqual(g_charge, Fraction(15))  # load 10 + 5
        # Discharging u=-3 -> battery-side 6 kWh; delivered = 6*0.9 = 5.4.
        g_discharge = grid_draw_for_u(Fraction(10), bat, -3)
        self.assertEqual(g_discharge, Fraction(23, 5))  # 10 - 5.4 = 4.6

    def test_lossy_battery_precharge_still_feasible_end_to_end(self):
        bat = BatterySpec(
            capacity_steps=16, initial_soc=4,
            charge_rate_steps=4, discharge_rate_steps=6,
            charge_efficiency="0.9", discharge_efficiency="0.9",
        )
        notice = make_notice("CUT", arrive_at=1, start=3, end=4, grid_cap=5)
        p = make_problem(
            loads=[5, 5, 6, 10, 10, 6],
            prices=["0.3", "0.3", "0.6", "1.0", "1.0", "0.6"],
            battery=bat,
            scenarios=[Scenario("cut", notices=(notice,))],
            pre_draws=[6, 6], demand_price="6",
        )
        sol = solve(p)
        r = sol.scenario_results["cut"]
        self.assertTrue(r.feasible, r.violations)
        for t in (3, 4):
            self.assertLessEqual(r.traces[t].grid_draw, Fraction(5))


if __name__ == "__main__":
    unittest.main()
