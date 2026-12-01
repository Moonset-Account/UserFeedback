"""Search compact conflict instances for the showcase property:
every scenario's clairvoyant bill is strictly below its bill under the
non-anticipative minimax policy, and clairvoyant prefix actions conflict on a
shared-prefix segment.  Uses the fast exact scaled solver."""
import sys, os, time, itertools
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from demand_scheduler import (
    make_problem, make_notice, BatterySpec, Scenario, solve, solve_clairvoyant,
)
from fractions import Fraction


def build(params):
    T = params["T"]
    loads = list(params["loads"])
    prices = list(params["prices"])
    bat = BatterySpec(
        capacity_steps=params["C"], initial_soc=params["soc0"],
        charge_rate_steps=params["cr"], discharge_rate_steps=params["dr"],
        soc_step_kwh=1,
        charge_efficiency=params.get("ec", "1"),
        discharge_efficiency=params.get("ed", "1"),
    )
    pre = params["pre"]
    dp = params["dp"]
    scenarios = []
    for key in ("A", "B", "N"):
        if key not in params:
            continue
        sp = params[key]
        if sp is None:
            scenarios.append(Scenario(scenario_id=key, kind="normal"))
        else:
            n = make_notice(f"N-{key}", arrive_at=sp["arr"], start=sp["s"],
                            end=sp["e"], grid_cap=sp["cap"])
            scenarios.append(Scenario(scenario_id=key, kind="curtailment", notices=(n,)))
    mw = params.get("maint")
    return make_problem(
        loads=loads, prices=prices, battery=bat, scenarios=tuple(scenarios),
        pre_draws=pre, demand_price=dp, segment_hours=1,
        maintenance_end=mw[0] if mw else None,
        maintenance_min_soc=mw[1] if mw else 0,
    )


def evaluate(params, timed=False):
    t0 = time.perf_counter()
    p = build(params)
    sol = solve(p)
    clair = solve_clairvoyant(p)
    dt = time.perf_counter() - t0
    gaps = {}
    for sid, c in clair.items():
        rb = sol.scenario_results[sid].total_bill
        gaps[sid] = rb - c.bill
    # conflict on shared node at t
    conflict_t = []
    for t in range(p.T):
        nids = {sol.tree.node_at[t][i] for i in range(len(p.scenarios))}
        acts = {s.scenario_id: clair[s.scenario_id].actions[t] for s in p.scenarios}
        if len(nids) == 1 and len(set(acts.values())) > 1:
            conflict_t.append((t, acts, sol.policy_action[next(iter(nids))]))
    return gaps, conflict_t, sol, clair, dt


def base_params():
    return dict(
        T=7,
        loads=[4, 4, 9, 9, 9, 9, 9],
        prices=["0.20", "0.20", "0.80", "0.80", "0.80", "1.20", "1.20"],
        C=8, soc0=2, cr=3, dr=5, ec="1", ed="1",
        pre=[8, 8], dp="6",
        A=dict(arr=1, s=2, e=3, cap=3),
        B=dict(arr=1, s=5, e=6, cap=4),
        N=None,
        maint=None,
    )


def main():
    winners = []
    # Grid over the key tension drivers.
    for pre in ([6, 6], [8, 8], [10, 10], [4, 8], [8, 4]):
        for dp in ("2", "4", "6", "8", "10", "14"):
            for capA in (2, 3, 4):
                for capB in (3, 4, 5):
                    for arr in ((1, 1), (2, 2), (1, 2)):
                        pa = base_params()
                        pa["pre"] = list(pre)
                        pa["dp"] = dp
                        pa["A"] = dict(arr=arr[0], s=max(arr[0]+1, 2), e=3, cap=capA)
                        pa["B"] = dict(arr=arr[1], s=5, e=6, cap=capB)
                        try:
                            gaps, ct, sol, clair, dt = evaluate(pa)
                        except Exception as ex:
                            continue
                        if not ct:
                            continue
                        if all(g > Fraction("0.02") for g in gaps.values()):
                            winners.append((min(float(g) for g in gaps.values()),
                                            sum(float(g) for g in gaps.values()),
                                            dt, pa, gaps, ct))
    winners.sort(key=lambda w: (-w[0], w[2]))
    print(f"winners: {len(winners)}")
    for w in winners[:12]:
        ming, sumg, dt, pa, gaps, ct = w
        print("=" * 100)
        print(f"min_gap={ming:.4f} sum_gap={sumg:.4f} time={dt:.3f}s")
        print(" params:", {k: pa[k] for k in ("pre", "dp", "C", "soc0", "cr", "dr")},
              "A=", pa["A"], "B=", pa["B"])
        print(" gaps:", {k: f"{float(v):.4f}" for k, v in gaps.items()})
        print(" conflict:", ct)
        p = build(pa)
        sol = solve(p)
        clair = solve_clairvoyant(p)
        for sid, c in clair.items():
            idx = [i for i, s in enumerate(p.scenarios) if s.scenario_id == sid][0]
            ra = [sol.policy_action[sol.tree.node_at[t][idx]] for t in range(p.T)]
            print(f"  {sid}: clair={c.actions} bill={float(c.bill):.3f} | robust={ra} bill={float(sol.scenario_results[sid].total_bill):.3f}")


if __name__ == "__main__":
    main()
