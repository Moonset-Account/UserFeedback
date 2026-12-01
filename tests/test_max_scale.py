"""Maximum supported scale from the specification: T = 12 segments and
S = 8 scenarios, with notifications arriving at many different boundaries
(including shared boundaries and late arrivals).  Also exercises the normal
scenario's maintenance-end SOC floor inside the same instance."""

import json
import time
import unittest

from demand_scheduler import (
    BatterySpec,
    Scenario,
    make_notice,
    make_problem,
    solve,
)


def build_max_scale_problem():
    T = 12
    loads = [4, 4, 4, 6, 6, 6, 8, 8, 8, 10, 10, 10]
    prices = ["0.30"] * 4 + ["0.70"] * 4 + ["1.20"] * 4
    battery = BatterySpec(
        capacity_steps=8, initial_soc=3,
        charge_rate_steps=2, discharge_rate_steps=3,
        charge_efficiency=1, discharge_efficiency=1,
    )

    # Seven distinct curtailment trajectories + one normal world = 8 scenarios.
    # (arrive_at, start, end, cap) chosen so every cut is physically coverable
    # by the discrete battery (cap >= max load in window - discharge rate).
    specs = [
        ("C1", 1, 2, 3, 5),
        ("C2", 2, 4, 5, 4),
        ("C3", 3, 6, 7, 6),
        ("C4", 4, 8, 9, 7),
        ("C5", 5, 9, 10, 8),
        ("C6", 2, 7, 8, 6),
        ("C7", 6, 10, 11, 9),
    ]
    scenarios = [Scenario(scenario_id="normal", kind="normal")]
    for cid, arr, s, e, cap in specs:
        n = make_notice(cid, arrive_at=arr, start=s, end=e, grid_cap=cap)
        scenarios.append(Scenario(scenario_id=cid, kind="curtailment", notices=(n,)))

    return make_problem(
        loads=loads,
        prices=prices,
        battery=battery,
        scenarios=tuple(scenarios),
        pre_draws=[6, 7],
        demand_price="5",
        segment_hours=1,
        maintenance_end=3,
        maintenance_min_soc=5,
    )


class TestMaxScale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.problem = build_max_scale_problem()
        t0 = time.perf_counter()
        cls.sol = solve(cls.problem, clairvoyant=True)
        cls.elapsed = time.perf_counter() - t0

    def test_dimensions_and_runtime(self):
        self.assertEqual(self.problem.T, 12)
        self.assertEqual(len(self.problem.scenarios), 8)
        self.assertLessEqual(len(self.sol.tree.nodes), 12 * 8)
        # Generous CI-friendly bound; the local synthetic instance is far faster.
        self.assertLess(self.elapsed, 20.0, f"solve took {self.elapsed:.1f}s")
        print(f"\n[max-scale] T=12 S=8 nodes={len(self.sol.tree.nodes)} "
              f"dp_states={self.sol.stats.dp_states} "
              f"robust+clair time={self.elapsed:.3f}s worst={float(self.sol.worst_bill):.2f}")

    def test_all_scenarios_feasible_with_full_traces(self):
        self.assertEqual(len(self.sol.scenario_results), 8)
        for sid, r in self.sol.scenario_results.items():
            self.assertTrue(r.feasible, msg=(sid, r.violations))
            self.assertEqual(len(r.traces), 12)
            self.assertEqual(len(r.grid_draws), 12)
            self.assertEqual(len(r.soc_at_end), 12)
            for s in r.soc_at_end:
                self.assertGreaterEqual(s, 0)
                self.assertLessEqual(s, 8)
            for tr in r.traces:
                if tr.scenario_cap is not None:
                    self.assertLessEqual(tr.grid_draw, tr.scenario_cap)
        # Normal scenario meets the maintenance floor after segment 3.
        normal = self.sol.scenario_results["normal"]
        self.assertGreaterEqual(normal.soc_at_end[3], 5)

    def test_worst_bill_is_the_max_and_dp_matches_simulation(self):
        bills = {sid: r.total_bill for sid, r in self.sol.scenario_results.items()}
        self.assertEqual(self.sol.worst_bill, max(bills.values()))
        self.assertEqual(self.sol.worst_scenario_id,
                         max(bills, key=lambda k: bills[k]))
        self.assertEqual(self.sol.dp_worst_bill, self.sol.worst_bill)
        # Clairvoyant lower bounds are no greater than the robust bills.
        for sid, c in self.sol.clairvoyant.items():
            self.assertLessEqual(c.bill, self.sol.scenario_results[sid].total_bill)

    def test_action_table_and_json_complete(self):
        self.assertEqual(len(self.sol.action_rows), len(self.sol.tree.nodes))
        self.assertEqual(set(self.sol.policy_action),
                         {n.node_id for n in self.sol.tree.nodes})
        payload = self.sol.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        reloaded = json.loads(text)
        self.assertEqual(len(reloaded["scenarios"]), 8)
        self.assertEqual(len(reloaded["action_table"]), len(self.sol.tree.nodes))
        self.assertIn("worst_bill", reloaded)


if __name__ == "__main__":
    unittest.main()
