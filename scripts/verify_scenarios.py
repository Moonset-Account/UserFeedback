"""Verify the n=5 interleaving scenario and the root-order contrast."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from matrix_chain_planner import (  # noqa: E402
    best_for_split_tree,
    find_plan,
    iter_split_trees,
    mac_min_cost,
    plans_for_split_tree,
    render_parenthesization,
)
from matrix_chain_planner.scenarios import (  # noqa: E402
    interleaving_chain_request,
    order_contrast_request,
)

LAB5 = [f"A{i}" for i in range(5)]
LAB4 = [f"A{i}" for i in range(4)]

print("=== n=5 interleaving cap=51 ===")
req = interleaving_chain_request(51)
print("dims", req.dims, "init", [(b.buffer_id, b.size) for b in req.initial_buffers()])
print("mac optimum", mac_min_cost(req.dims))
res = find_plan(req)
print(res.status, res.diagnostics)
p = res.plan
print("CHOSEN", p.parenthesization, "macs", p.total_macs, "peak", p.peak_memory,
      "key", p.candidate_key)
for s in p.steps:
    print("  ", s.order, s.kind, s.step_id, "macs", s.macs, "peak", s.peak_in_segment,
          "live_after", s.live_after, "reads", s.reads)
for b in p.memory_table.lifecycle:
    print("   life", b.buffer_id, b.size, "born", b.born_segment, "death", b.death_segment,
          "reads", b.read_segments)

print()
print("=== n=5 cap=50 ===")
res50 = find_plan(interleaving_chain_request(50))
print(res50.status, res50.diagnostics)

print()
print("=== n=4 order contrast, balanced tree ((A0A1)(A2A3)) ===")
req4 = order_contrast_request()
balanced = [t for t in iter_split_trees(4)
            if render_parenthesization(t, LAB4) == "((A0*A1)*(A2*A3))"][0]
plans = plans_for_split_tree(req4, balanced)
root_order = {}
for pl in plans:
    root = pl.choice
    # root NodeChoice is the top of the choice tree
    lf = root.left_first
    root_order.setdefault(lf, []).append(pl)
for lf, ps in sorted(root_order.items()):
    best = min(ps, key=lambda x: (x.peak_memory, x.cost, x.candidate_key))
    print(f"root left_first={lf}: plans={len(ps)} best peak={best.peak_memory} "
          f"cost={best.cost} key={best.candidate_key[:80]}")
    for s in best.steps:
        print("    ", s.order, s.step_id, "peak", s.peak_in_segment, "reads", s.reads)
    for b in best.memory_table.lifecycle:
        if b.buffer_id == "B0":
            print("     B0 lifecycle death", b.death_segment, "reads", b.read_segments)
