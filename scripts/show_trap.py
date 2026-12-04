"""Print the canonical remote-view trap analysis (manual validation helper)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from matrix_chain_planner import (  # noqa: E402
    best_for_split_tree,
    build_mac_optimal_trees,
    find_plan,
    mac_min_cost,
    render_parenthesization,
)
from matrix_chain_planner.scenarios import remote_view_trap_request  # noqa: E402

LABELS = ["A0", "A1", "A2", "A3"]


def main() -> None:
    cap = int(sys.argv[1]) if len(sys.argv) > 1 else 45
    req = remote_view_trap_request(memory_cap=cap)
    print("dims", req.dims)
    print("initial buffers", [(b.buffer_id, b.size) for b in req.initial_buffers()])
    opt_trees = build_mac_optimal_trees(req.dims)
    print("num mac-opt trees", len(opt_trees), "opt mac", mac_min_cost(req.dims))
    for t in opt_trees:
        bf, bo = best_for_split_tree(req, t)
        print("OPT TREE", render_parenthesization(t, LABELS),
              "best_overall peak", bo.peak_memory, "cost", bo.cost,
              "feasible_at_cap", bf is not None)
        for s in bo.steps:
            print("    ", s.order, s.kind, s.step_id,
                  "peak", s.peak_in_segment, "live_after", s.live_after,
                  "reads", s.reads)
        for seg in bo.memory_table.segments:
            print("      seg", seg.segment, seg.kind,
                  "born", [(e.buffer_id, e.size) for e in seg.born],
                  "died", [(d.buffer_id, d.death_segment) for d in seg.died],
                  "peak", seg.peak_in_segment)

    res = find_plan(req)
    print("RESULT", res.status, "|", res.diagnostics)
    if res.plan is not None:
        print(res.plan.render())

    req44 = remote_view_trap_request(memory_cap=44)
    res44 = find_plan(req44)
    print("CAP=44:", res44.status, "|", res44.diagnostics)


if __name__ == "__main__":
    main()
