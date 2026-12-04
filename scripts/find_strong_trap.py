"""Fast search for a STRONG remote-view trap (late-segment collision).

Compact independent peak simulator used only to pick synthetic numbers; every
chosen scenario is afterwards re-checked through the real package compiler
and asserted in tests.
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from matrix_chain_planner.chain import (  # noqa: E402
    SplitLeaf,
    SplitNode,
    iter_split_trees,
    render_parenthesization,
    tree_macs,
)

LABELS5 = [f"A{i}" for i in range(5)]


def leaf_bid(n: int, i: int) -> str:
    return "B0" if i == 0 or i == n - 1 else f"B{i}"


def buffer_sizes(dims: List[int]) -> Dict[str, int]:
    n = len(dims) - 1
    sizes: Dict[str, int] = {}
    for i in range(n):
        bid = leaf_bid(n, i)
        sizes[bid] = max(sizes.get(bid, 0), dims[i] * dims[i + 1])
    return sizes


def count_nodes(tree) -> int:
    if isinstance(tree, SplitLeaf):
        return 0
    return 1 + count_nodes(tree.left) + count_nodes(tree.right)


def emit(tree, dims, mask, pos, actions):
    n = len(dims) - 1
    if isinstance(tree, SplitLeaf):
        return leaf_bid(n, tree.index)
    assert isinstance(tree, SplitNode)
    left_first = bool((mask >> pos[0]) & 1)
    pos[0] += 1
    if left_first:
        ref_l = emit(tree.left, dims, mask, pos, actions)
        ref_r = emit(tree.right, dims, mask, pos, actions)
    else:
        ref_r = emit(tree.right, dims, mask, pos, actions)
        ref_l = emit(tree.left, dims, mask, pos, actions)
    out_id = f"O{tree.l}:{tree.r}"
    actions.append({
        "step": f"mul[{tree.l},{tree.r})",
        "reads": (ref_l, ref_r),
        "born": ((out_id, dims[tree.l] * dims[tree.r]),),
    })
    return out_id


def simulate(dims: List[int], tree: SplitNode, mask: int):
    """Return (peak, segment_rows) with exact last-use liveness."""
    sizes = buffer_sizes(dims)
    actions: List[dict] = []
    emit(tree, dims, mask, [0], actions)
    read_segs: Dict[str, List[int]] = {}
    for idx, a in enumerate(actions, start=1):
        for bid in a["reads"]:
            read_segs.setdefault(bid, []).append(idx)
    last = {b: max(s) for b, s in read_segs.items()}

    rows = [{"seg": 0, "step": "init", "peak": sum(sizes.values()),
             "live_after": tuple(sorted(sizes))}]
    live = set(sizes)
    peak = rows[0]["peak"]
    for idx, a in enumerate(actions, start=1):
        for bid, sz in a["born"]:
            sizes[bid] = sz
        before = sum(sizes[b] for b in live)
        born_sum = sum(sz for _, sz in a["born"])
        seg_peak = before + born_sum
        peak = max(peak, seg_peak)
        deaths = {b for b in live if last.get(b) == idx}
        live = (live - deaths) | {bid for bid, _ in a["born"]}
        rows.append({
            "seg": idx, "step": a["step"], "peak": seg_peak,
            "live_after": tuple(sorted(live)),
            "b0_live_before": "B0" in rows[idx - 1]["live_after"],
        })
    return peak, rows


def tree_best_peak(dims, tree):
    internal = count_nodes(tree)
    best = None
    best_mask = None
    best_rows = None
    for mask in range(1 << internal):
        peak, rows = simulate(dims, tree, mask)
        if best is None or peak < best:
            best, best_mask, best_rows = peak, mask, rows
    return best, best_mask, best_rows


def scan_n5(lo=2, hi=8, top=15):
    results = []
    for a, b, c, d in itertools.product(range(lo, hi + 1), repeat=4):
        dims = [a, b, c, d, b, a]  # endpoint transpose alias A0 <-> A4
        rows = []
        for t in iter_split_trees(5):
            pk, mask, detail = tree_best_peak(dims, t)
            rows.append((tree_macs(dims, t), pk, t, mask, detail))
        opt_mac = min(r[0] for r in rows)
        opt_rows = [r for r in rows if r[0] == opt_mac]
        opt_peak = min(r[1] for r in opt_rows)
        alt_rows = [r for r in rows if r[0] > opt_mac and r[1] < opt_peak]
        if not alt_rows:
            continue
        # Strong-trap score: an opt tree's binding peak is a late segment
        # (seg >= 2) while B0 is alive at the start of that segment.
        strong = 0
        strong_detail = []
        for mac, pk, t, mask, detail in opt_rows:
            for row in detail:
                if row["seg"] >= 2 and row["peak"] == pk and row.get("b0_live_before"):
                    strong += 1
                    strong_detail.append((render_parenthesization(t, LABELS5),
                                          row["seg"], row["step"], pk))
        best_alt = min(alt_rows, key=lambda r: (r[1], r[0]))
        results.append((opt_peak, best_alt[1], dims, opt_mac, opt_rows,
                        best_alt, strong, strong_detail))
    results.sort(key=lambda r: (r[6], r[0] - r[1]), reverse=True)
    for opt_peak, alt_peak, dims, opt_mac, opt_rows, best_alt, strong, details in results[:top]:
        print("DIMS", dims, "opt_mac", opt_mac, "opt_peak", opt_peak,
              "best_alt_mac", best_alt[0], "alt_peak", alt_peak, "strong_hits", strong)
        for tmac, tpk, t, mask, _ in opt_rows:
            print("   OPT", tmac, tpk, render_parenthesization(t, LABELS5), "mask", mask)
        print("   ALT ", best_alt[0], best_alt[1],
              render_parenthesization(best_alt[2], LABELS5), "mask", best_alt[3])
        for dl in details[:5]:
            print("      strong late peak:", dl)
        print()
    print("candidates:", len(results))


if __name__ == "__main__":
    scan_n5()
