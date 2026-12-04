import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collections import Counter  # noqa: E402

from matrix_chain_planner import (  # noqa: E402
    best_for_split_tree,
    build_mac_optimal_trees,
    enumerate_plans,
    render_parenthesization,
    tree_macs,
)
from matrix_chain_planner.scenarios import interleaving_chain_request  # noqa: E402

req = interleaving_chain_request(51)
opts = build_mac_optimal_trees(req.dims)
print("opt trees:", len(opts))
for t in opts:
    bf, bo = best_for_split_tree(req, t)
    print(render_parenthesization(t, [f"A{i}" for i in range(5)]),
          "mac", tree_macs(req.dims, t),
          "bestOverallPeak", bo.peak_memory,
          "feasibleAt51", bf is not None)

plans = enumerate_plans(req)
feas = [p for p in plans if p.feasible]
print("total", len(plans), "feasible", len(feas))
c = Counter((p.total_macs, p.peak_memory, p.parenthesization) for p in feas)
for k, v in sorted(c.items()):
    print(v, k)
