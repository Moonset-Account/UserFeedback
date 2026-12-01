import sys, os, time, signal, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _alarm(signum, frame):
    raise TimeoutError("tune run exceeded alarm")
signal.signal(signal.SIGALRM, _alarm)
signal.alarm(120)

from demand_scheduler import build_showcase_problem, solve, solve_clairvoyant
from demand_scheduler.showcase import compute_showcase_check

p = build_showcase_problem()
print("T =", p.T, "scenarios =", [s.scenario_id for s in p.scenarios], flush=True)
t0 = time.perf_counter()
sol = solve(p, clairvoyant=False)
t1 = time.perf_counter()
print(f"robust solve: {t1-t0:.3f}s states={sol.stats.dp_states} evals={sol.stats.action_evaluations} nodes={sol.stats.tree_nodes}", flush=True)
clair = solve_clairvoyant(p)
t2 = time.perf_counter()
print(f"clairvoyant x3: {t2-t1:.3f}s", flush=True)
sol.clairvoyant = clair
chk = compute_showcase_check(sol)
print("worst robust:", float(sol.worst_bill), sol.worst_scenario_id)
for sid, c in clair.items():
    rb = sol.scenario_results[sid].total_bill
    idx = [i for i, s in enumerate(p.scenarios) if s.scenario_id == sid][0]
    robust_actions = [sol.policy_action[sol.tree.node_at[t][idx]] for t in range(p.T)]
    print(f"{sid:8s} clair={float(c.bill):.4f} robust={float(rb):.4f} gap={float(rb-c.bill):.4f}")
    print("   clair :", c.actions)
    print("   robust:", robust_actions)
print("conflict segments:")
for cs in chk["common_prefix_conflict_segments"]:
    print("  ", cs)
print("all cheaper:", chk["all_scenarios_have_cheaper_clairvoyant"],
      "conflict_exists:", chk["conflict_exists"],
      "robust beats naive:", chk["robust_beats_every_naive_pick"])
for sid, n in chk["naive_side_picking"].items():
    print("naive", sid, "worst", round(n["worst_bill"], 4), "feasible", n["all_feasible"],
          "viol", n["violation_count"], "bills", {k: round(v, 3) for k, v in n["bills"].items()})
print("OK", flush=True)
