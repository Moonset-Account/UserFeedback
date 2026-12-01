"""Core solver correctness: hand-computed optima and exhaustive enumeration
cross-check on a tiny branching instance."""

import json
import unittest
from fractions import Fraction

from demand_scheduler import (
    BatterySpec,
    Scenario,
    brute_force_optimum,
    make_notice,
    make_problem,
    solve,
)


def arbitrage_problem(demand_price="0"):
    bat = BatterySpec(
        capacity_steps=4, initial_soc=0,
        charge_rate_steps=2, discharge_rate_steps=2,
        charge_efficiency=1, discharge_efficiency=1,
    )
    return make_problem(
        loads=[2, 2, 8, 8],
        prices=["0.3", "0.3", "1.2", "1.2"],
        battery=bat,
        scenarios=[Scenario(scenario_id="normal", kind="normal")],
        pre_draws=[0, 0],
        demand_price=demand_price,
    )


class TestHandComputedOptima(unittest.TestCase):
    def test_pure_price_arbitrage_matches_hand_calculation(self):
        p = arbitrage_problem()
        sol = solve(p)
        r = sol.scenario_results["normal"]
        # Charge +2 in each cheap segment (g=4, cost 1.2 each), discharge -2
        # in each expensive segment (g=6, cost 7.2 each): 2*1.2 + 2*7.2 = 16.8.
        self.assertEqual(r.total_bill, Fraction("84/5"))
        self.assertEqual(r.soc_at_end, [2, 4, 2, 0])
        self.assertEqual(r.grid_draws, [Fraction(4), Fraction(4), Fraction(6), Fraction(6)])
        self.assertEqual(sol.worst_bill, Fraction("84/5"))
        # The DP value and the independent simulator agree exactly.
        self.assertEqual(sol.dp_worst_bill, sol.worst_bill)

    def test_zero_rates_battery_passes_load_through(self):
        bat = BatterySpec(
            capacity_steps=2, initial_soc=0,
            charge_rate_steps=0, discharge_rate_steps=0,
        )
        p = make_problem(
            loads=[10, 11, 12], prices=[1, 1, 1], battery=bat,
            scenarios=[Scenario("normal", kind="normal")],
            pre_draws=[7, 8], demand_price=10,
        )
        sol = solve(p)
        r = sol.scenario_results["normal"]
        # Energy = 33. Peak window mean = max(25/3, 29/3, 11) = 11.
        self.assertEqual(r.energy_cost, Fraction(33))
        self.assertEqual(r.demand_peak_mean, Fraction(11))
        self.assertEqual(r.demand_charge, Fraction(110))
        self.assertEqual(r.total_bill, Fraction(143))
        self.assertTrue(all(tr.action_u == 0 for tr in r.traces))

    def test_plain_float_inputs_and_json_output(self):
        p = make_problem(
            loads=[2.0, 2.0, 8.0, 8.0],
            prices=[0.3, 0.3, 1.2, 1.2],
            battery=BatterySpec(4, 0, 2, 2),
            scenarios=[Scenario("normal")],
            pre_draws=[0.0, 0.0],
            demand_price=0.0,
        )
        sol = solve(p)
        payload = sol.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("worst_bill", text)
        self.assertAlmostEqual(payload["worst_bill"], 16.8, places=9)
        # All scenario rows are JSON-safe plain types.
        json.loads(sol.to_json())


    def test_single_segment_horizon_uses_both_pre_draws(self):
        # T=1: the only demand window is (g_-2, g_-1, g0) = (8, 9, g0).
        # Max discharge u=-2 -> g0=8 -> mean 25/3; bill = 8 + 2*(25/3)=74/3,
        # which beats u=-1 (79/3) and idle (28).
        bat = BatterySpec(
            capacity_steps=4, initial_soc=2,
            charge_rate_steps=2, discharge_rate_steps=2,
        )
        p = make_problem(
            loads=[10], prices=[1], battery=bat,
            scenarios=[Scenario("only", kind="normal")],
            pre_draws=[8, 9], demand_price=2,
        )
        sol = solve(p)
        r = sol.scenario_results["only"]
        self.assertEqual(r.traces[0].action_u, -2)
        self.assertEqual(r.grid_draws[0], Fraction(8))
        self.assertEqual(r.demand_peak_mean, Fraction(25, 3))
        self.assertEqual(r.total_bill, Fraction(74, 3))


class TestBruteForceCrossCheck(unittest.TestCase):
    def _tiny_branching_problem(self):
        bat = BatterySpec(
            capacity_steps=4, initial_soc=1,
            charge_rate_steps=1, discharge_rate_steps=2,
            charge_efficiency=Fraction("1"), discharge_efficiency=Fraction("1"),
        )
        notice_a = make_notice("NA", arrive_at=1, start=2, end=2, grid_cap=4)
        notice_b = make_notice("NB", arrive_at=1, start=1, end=1, grid_cap=5)
        return make_problem(
            loads=[4, 6, 6],
            prices=["0.3", "0.8", "0.8"],
            battery=bat,
            scenarios=[
                Scenario("A", kind="curtailment", notices=(notice_a,)),
                Scenario("B", kind="curtailment", notices=(notice_b,)),
            ],
            pre_draws=[2, 2],
            demand_price="2",
        )

    def test_dp_optimum_equals_exhaustive_enumeration(self):
        p = self._tiny_branching_problem()
        sol = solve(p)
        best_bill, best_assignment, checked = brute_force_optimum(p)
        self.assertIsNotNone(best_bill, "brute force found no feasible policy")
        # 5 tree nodes * 4 actions per node = 4^5 = 1024 assignments.
        self.assertLessEqual(checked, 1024)
        self.assertEqual(sol.worst_bill, best_bill)
        # The DP's own assignment is among the exhaustive best assignments.
        from demand_scheduler.engine import evaluate_tree_policy
        ev = evaluate_tree_policy(p, sol.policy_action)
        self.assertTrue(ev.feasible)
        self.assertEqual(ev.worst_bill, best_bill)

    def test_action_table_covers_every_tree_node(self):
        p = self._tiny_branching_problem()
        sol = solve(p)
        self.assertEqual(set(sol.policy_action), {n.node_id for n in sol.tree.nodes})
        # Five nodes: root at t0 + two branches at t1 + two at t2.
        self.assertEqual(len(sol.tree.nodes), 5)
        self.assertEqual(len(sol.action_rows), 5)


if __name__ == "__main__":
    unittest.main()
