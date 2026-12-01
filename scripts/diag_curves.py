import sys, os, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fractions import Fraction
from demand_scheduler.model import (
    make_problem, make_notice, BatterySpec, Scenario,
)
from demand_scheduler.tree import build_tree
from demand_scheduler.engine import ScaledContext
from demand_scheduler.evaluate import simulate_tree_policy


def cost_curve(problem):
    """For the (single) root node at t=0, compute the optimal minimax... no:
    compute each scenario's own optimal bill conditional on root action u0 by
    running the exact scaled DP on the problem's tree but restricting the root
    node action to each candidate u."""
    tree = build_tree(problem)
    T = problem.T
    b = problem.battery
    ctx = ScaledContext(problem)
    root = tree.nodes[tree.roots[0]]
    assert root.depth == 0 and len(tree.roots) == 1

    # Generic backward DP over the (possibly branching) tree, with an optional
    # forced root action. Returns dict u0 -> scaled worst value and the
    # per-scenario simulated bills under the recovered policy? We only need
    # per-scenario cost curves: solve each scenario as its own chain with u0
    # forced, using the same recurrence on a one-scenario tree built from a
    # problem containing only that scenario with ALL notices at arrive 0
    # (clairvoyant) -- but then t0 node is a chain and we force u0.
    from dataclasses import replace
    from demand_scheduler.engine import solve

    curves = {}
    for sc in problem.scenarios:
        fn = tuple(replace(n, arrive_at=0) for n in sc.notices)
        p_sc = replace(problem, scenarios=(replace(sc, notices=fn),))
        t_sc = build_tree(p_sc)
        ctx_sc = ScaledContext(p_sc)
        # one chain node per depth
        chain = [t_sc.node_at[t][0] for t in range(T)]
        cache = {}
        choice = {}

        def dp(t, soc, g2, g1, hp):
            nid = chain[t]
            key = (t, soc, g2, g1, hp)
            if key in cache:
                return cache[key]
            node = t_sc.nodes[nid]
            best = None
            for u, G in _cands(p_sc, ctx_sc, node, soc):
                hw = g2 + g1 + G
                npk = hw if hp is None else max(hp, hw)
                if t == T - 1:
                    val = ctx_sc.price_k[t] * G + ctx_sc.dc * npk
                else:
                    cv = dp(t + 1, soc + u, g1, G, npk)
                    if cv is None:
                        continue
                    val = ctx_sc.price_k[t] * G + cv[0]
                if best is None or val < best[0]:
                    best = (val, u)
            cache[key] = best
            return best

        def _cands(p, c, node, soc):
            bb = p.battery
            lo = max(-bb.discharge_rate_steps, -soc)
            hi = min(bb.charge_rate_steps, bb.capacity_steps - soc)
            capk = c.cap_k(node.group_cap)
            out = []
            for u in range(lo, hi + 1):
                se = soc + u
                if not (0 <= se <= bb.capacity_steps):
                    continue
                G = c.g_k[node.depth][u]
                if G < 0 or (capk is not None and G > capk):
                    continue
                if node.floor_soc_end is not None and se < node.floor_soc_end:
                    continue
                out.append((u, G))
            return out

        init = (b.initial_soc, ctx_sc.pre_g[0], ctx_sc.pre_g[1], None)
        # Force each possible u0 and get optimal continuation value.
        soc0, g2, g1, hp = init
        rows = []
        lo0 = max(-b.discharge_rate_steps, -soc0)
        hi0 = min(b.charge_rate_steps, b.capacity_steps - soc0)
        cap0 = ctx_sc.cap_k(t_sc.nodes[chain[0]].group_cap)
        for u0 in range(lo0, hi0 + 1):
            G0 = ctx_sc.g_k[0][u0]
            se = soc0 + u0
            if G0 < 0 or (cap0 is not None and G0 > cap0):
                rows.append((u0, None))
                continue
            hw = g2 + g1 + G0
            npk = hw if hp is None else max(hp, hw)
            if T == 1:
                val = ctx_sc.price_k[0] * G0 + ctx_sc.dc * npk
            else:
                cv = dp(1, se, g1, G0, npk)
                if cv is None:
                    rows.append((u0, None))
                    continue
                val = ctx_sc.price_k[0] * G0 + cv[0]
            bill = Fraction(val, ctx_sc.K * ctx_sc.K)
            rows.append((u0, float(bill)))
        curves[sc.scenario_id] = rows
    return curves


def make_candidate(**kw):
    base = dict(
        T=7,
        loads=[4, 4, 9, 9, 9, 9, 9],
        prices=["0.20", "0.20", "0.80", "0.80", "0.80", "1.20", "1.20"],
        C=8, soc0=2, cr=3, dr=5, ec="1", ed="1",
        pre=[8, 8], dp="6",
    )
    base.update(kw)
    bat = BatterySpec(base["C"], base["soc0"], base["cr"], base["dr"],
                      charge_efficiency=base.get("ec", "1"),
                      discharge_efficiency=base.get("ed", "1"))
    scs = []
    for sid, sp in base["scenarios"].items():
        if sp is None:
            scs.append(Scenario(scenario_id=sid, kind="normal"))
        else:
            n = make_notice(f"N-{sid}", arrive_at=sp["arr"], start=sp["s"],
                            end=sp["e"], grid_cap=sp["cap"])
            scs.append(Scenario(scenario_id=sid, notices=(n,)))
    return make_problem(loads=base["loads"], prices=base["prices"], battery=bat,
                        scenarios=tuple(scs), pre_draws=base["pre"],
                        demand_price=base["dp"])


if __name__ == "__main__":
    from demand_scheduler import solve, solve_clairvoyant
    configs = [
        dict(pre=[9, 9], dp="8", C=10, soc0=3, cr=4, dr=6, scenarios={
            "A": dict(arr=1, s=2, e=3, cap=4),
            "B": dict(arr=1, s=5, e=6, cap=5),
        }),
        dict(pre=[10, 10], dp="10", C=10, soc0=3, cr=4, dr=6, scenarios={
            "A": dict(arr=1, s=2, e=3, cap=4),
            "B": dict(arr=1, s=5, e=6, cap=5),
        }),
        dict(pre=[8, 8], dp="6", C=12, soc0=4, cr=4, dr=6, scenarios={
            "A": dict(arr=1, s=2, e=4, cap=4),
            "B": dict(arr=2, s=5, e=6, cap=5),
        }),
        dict(pre=[9, 9], dp="6", C=12, soc0=4, cr=5, dr=6, ec="0.95", ed="0.95", scenarios={
            "A": dict(arr=2, s=3, e=4, cap=5),
            "B": dict(arr=1, s=5, e=6, cap=6),
        }),
    ]
    for k, kw in enumerate(configs):
        print("#" * 100)
        print("config", k, {kk: vv for kk, vv in kw.items() if kk != "scenarios"},
              "scenarios=", kw["scenarios"])
        try:
            p = make_candidate(**kw)
            curves = cost_curve(p)
            for sid, rows in curves.items():
                print(f"  scenario {sid} cost(u0):")
                print("   ", "  ".join(f"u={u:+d}:{('inf' if v is None else round(v,3))}" for u, v in rows))
            sol = solve(p)
            clair = solve_clairvoyant(p)
            print("  robust worst:", round(float(sol.worst_bill), 4), sol.worst_scenario_id,
                  "u0=", sol.policy_action[0])
            for sid, c in clair.items():
                rb = sol.scenario_results[sid].total_bill
                idx = [i for i, s in enumerate(p.scenarios) if s.scenario_id == sid][0]
                ra = [sol.policy_action[sol.tree.node_at[t][idx]] for t in range(p.T)]
                print(f"  {sid}: clair_bill={float(c.bill):.3f} robust_bill={float(rb):.3f} "
                      f"gap={float(rb-c.bill):.4f}")
                print(f"     clair actions={c.actions}")
                print(f"     robust      ={ra}")
        except Exception:
            traceback.print_exc()
