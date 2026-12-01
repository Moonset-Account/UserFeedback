import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from demand_scheduler import (
    make_problem, make_notice, BatterySpec, Scenario, solve,
    solve_clairvoyant, build_tree,
)
from fractions import Fraction

# Tiny arbitrage test: T=4, demand price 0
bat = BatterySpec(capacity_steps=4, initial_soc=0, charge_rate_steps=2,
                  discharge_rate_steps=2, charge_efficiency=1, discharge_efficiency=1)
p = make_problem(
    loads=[2, 2, 8, 8],
    prices=["0.3", "0.3", "1.2", "1.2"],
    battery=bat,
    scenarios=[Scenario(scenario_id="normal", kind="normal")],
    pre_draws=[0, 0],
    demand_price=0,
)
sol = solve(p)
print(sol.render_report())
r = sol.scenario_results["normal"]
print("bill", r.total_bill, "expected", Fraction("84/5"), "soc", r.soc_at_end, "g", r.grid_draws)
