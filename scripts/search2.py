"""Fast search for the showcase conflict using exact per-scenario cost curves
over the shared segment-0 action (notices all arrive at boundary 1, so the
t>=1 branch continuation is identical in the curve DP and the real tree)."""
import sys, os, random, time, traceback
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from fractions import Fraction
import diag_curves as dc
from demand_scheduler import solve, solve_clairvoyant


def curve_winner(kw):
    p = dc.make_candidate(**kw)
    curves = dc.cost_curve(p)
    sids = list(curves.keys())
    # bill_s(u) dict for feasible u
    table = {}
    for sid, rows in curves.items():
        table[sid] = {u: v for u, v in rows if v is not None}
    us = set.intersection(*[set(t) for t in table.values()]) if table else set()
    if not us:
        return None
    # predicted minimax shared u0
    best_u = None
    best_max = None
    for u in sorted(us):
        m = max(table[s][u] for s in sids)
        if best_max is None or m < best_max - 1e-12 or (abs(m - best_max) < 1e-12 and (best_u is None or u < best_u)):
            best_max, best_u = m, u
    gaps = {}
    for s in sids:
        gaps[s] = table[s][best_u] - min(table[s].values())
    return dict(p=p, curves=curves, table=table, u=best_u, worst=best_max,
                gaps=gaps, sids=sids)


def random_config(rng):
    T = 7
    # Load/tariff shape with cheap t0,t1 and expensive later segments.
    loads = [rng.choice([3, 4, 5]), rng.choice([3, 4, 5]),
             rng.choice([8, 9, 10]), rng.choice([8, 9, 10]),
             rng.choice([8, 9, 10]), rng.choice([9, 10, 11]),
             rng.choice([9, 10, 11])]
    prices = [rng.choice(["0.20", "0.30"]), rng.choice(["0.20", "0.30"]),
              rng.choice(["0.70", "0.90"]), rng.choice(["0.70", "0.90"]),
              rng.choice(["0.70", "0.90"]), rng.choice(["1.10", "1.30"]),
              rng.choice(["1.10", "1.30"])]
    C = rng.choice([8, 10, 12, 14])
    soc0 = rng.choice([2, 3, 4])
    cr = rng.choice([3, 4, 5])
    dr = rng.choice([5, 6, 7])
    eff = rng.choice(["1", "0.95", "0.9"])
    pre = [rng.choice([6, 8, 9, 10, 12]), rng.choice([6, 8, 9, 10, 12])]
    dp = rng.choice(["4", "6", "8", "10", "12", "15", "20"])
    # Curtailment windows: A early (t2-3 or t2-4), B late (t5-6).
    a_end = rng.choice([3, 4])
    loadA = max(loads[2:a_end + 1])
    capA = rng.choice([max(2, loadA - dr + 1), max(2, loadA - dr + 2),
                       max(2, loadA - dr + 3), loadA - 2])
    capA = min(capA, loadA - 1)
    loadB = max(loads[5:7])
    capB = rng.choice([max(2, loadB - dr + 1), max(2, loadB - dr + 2),
                       max(2, loadB - dr + 3), loadB - 2])
    capB = min(capB, loadB - 1)
    scenarios = {
        "A": dict(arr=1, s=2, e=a_end, cap=capA),
        "B": dict(arr=1, s=5, e=6, cap=capB),
    }
    if rng.random() < 0.35:
        scenarios["N"] = None
    return dict(T=T, loads=loads, prices=prices, C=C, soc0=min(soc0, C),
                cr=cr, dr=dr, ec=eff, ed=eff, pre=pre, dp=dp, scenarios=scenarios)


def main():
    rng = random.Random(20261202)
    winners = []
    errors = 0
    t0 = time.perf_counter()
    N_TRIES = 600
    for i in range(N_TRIES):
        kw = random_config(rng)
        try:
            res = curve_winner(kw)
        except Exception:
            errors += 1
            continue
        if res is None:
            continue
        ming = min(res["gaps"].values())
        if ming > 0.05:  # strict, meaningful gap for every scenario
            winners.append((ming, sum(res["gaps"].values()), kw, res))
    print(f"tried {N_TRIES}, errors {errors}, winners {len(winners)}, "
          f"elapsed {time.perf_counter()-t0:.1f}s", flush=True)
    winners.sort(key=lambda w: (-w[0], -w[1]))
    for rank, (ming, sumg, kw, res) in enumerate(winners[:8]):
        print("=" * 100)
        print(f"RANK {rank} min_gap={ming:.4f} sum={sumg:.4f} predicted u0={res['u']} worst={res['worst']:.3f}")
        print(" kw=", {k: v for k, v in kw.items() if k != "scenarios"})
        print(" scenarios=", kw["scenarios"])
        print(" gaps=", {s: round(g, 4) for s, g in res["gaps"].items()})
        for s in res["sids"]:
            print(f"   curve {s}:", " ".join(f"u{u}:{v:.2f}" for u, v in sorted(res["table"][s].items())))
        # Confirm with the real solver.
        try:
            p = dc.make_candidate(**kw)
            sol = solve(p, clairvoyant=True)
            print(" CONFIRM robust u0 =", sol.policy_action[0],
                  "worst=", round(float(sol.worst_bill), 4), sol.worst_scenario_id)
            for sid, c in sol.clairvoyant.items():
                rb = sol.scenario_results[sid].total_bill
                idx = [i for i, s in enumerate(p.scenarios) if s.scenario_id == sid][0]
                ra = [sol.policy_action[sol.tree.node_at[t][idx]] for t in range(p.T)]
                print(f"   {sid}: clair={float(c.bill):.3f} robust={float(rb):.3f} "
                      f"gap={float(rb-c.bill):.4f}")
                print(f"      clair actions {c.actions}")
                print(f"      robust      {ra}")
        except Exception:
            traceback.print_exc()


if __name__ == "__main__":
    main()
