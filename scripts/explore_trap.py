"""Dev/exploration helper: scan small chains for the remote-view trap.

Not part of the shipped test suite; used to pick concrete numbers that the
tests assert against.  Run: python3 scripts/explore_trap.py
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from matrix_chain_planner import (  # noqa: E402
    KernelSpec,
    Layout,
    MatrixInput,
    PlanRequest,
    build_mac_optimal_trees,
    mac_min_cost,
    render_parenthesization,
)
from matrix_chain_planner.chain import LeafChoice, NodeChoice, SplitLeaf, SplitNode, SplitTree  # noqa: E402
from matrix_chain_planner.compile import compile_choice  # noqa: E402

R = Layout.ROW_MAJOR
ALL = frozenset({R, Layout.COL_MAJOR})
KERNEL = KernelSpec("k", frozenset({(R, R, R)}), workspace=0)


def make_request(dims, alias_endpoints=True, workspace=0, restrict_layouts=False):
    n = len(dims) - 1
    mats = []
    for i in range(n):
        if alias_endpoints and i == n - 1:
            bid = "B0"  # last occurrence is a transpose view of A0's buffer
            allowed = frozenset({Layout.COL_MAJOR}) if restrict_layouts else ALL
        elif i == 0 and alias_endpoints:
            bid = "B0"
            allowed = frozenset({R}) if restrict_layouts else ALL
        else:
            bid = f"B{i}"
            allowed = ALL
        mats.append(MatrixInput(i, dims[i], dims[i + 1], bid, allowed, name=f"A{i}"))
    k = KernelSpec(
        "k",
        frozenset({(R, R, R), (Layout.COL_MAJOR, Layout.COL_MAJOR, Layout.COL_MAJOR)}),
        workspace=workspace,
    )
    return PlanRequest(tuple(mats), kernels=[k])


def node_count(tree: SplitTree) -> int:
    if isinstance(tree, SplitLeaf):
        return 0
    return 1 + node_count(tree.left) + node_count(tree.right)


def fixed_choice(tree: SplitTree, flags: Tuple[bool, ...], pos: List[int]):
    if isinstance(tree, SplitLeaf):
        return LeafChoice(tree.index, R)
    assert isinstance(tree, SplitNode)
    lf = flags[pos[0]]
    pos[0] += 1
    left = fixed_choice(tree.left, flags, pos)
    right = fixed_choice(tree.right, flags, pos)
    return NodeChoice(tree.l, tree.r, tree.split, left, right, lf, "k", (R, R, R))


def tree_min_peak(req, tree):
    """Min peak over child-order assignments with fixed zero-copy layouts."""
    internal = node_count(tree)
    best = None
    best_flags = None
    for mask in range(1 << internal):
        flags = tuple(bool((mask >> i) & 1) for i in range(internal))
        ch = fixed_choice(tree, flags, [0])
        plan = compile_choice(req, ch)
        if best is None or plan.peak_memory < best:
            best = plan.peak_memory
            best_flags = flags
    return best, best_flags


def iter_nodes(tree):
    if isinstance(tree, SplitNode):
        yield tree
        yield from iter_nodes(tree.left)
        yield from iter_nodes(tree.right)


def scan(n=4, lo=2, hi=7, max_results=10):
    found = []
    for dims in itertools.product(range(lo, hi + 1), repeat=n + 1):
        # endpoint transpose alias feasibility
        if dims[0] != dims[n] or dims[1] != dims[n - 1]:
            continue
        req = make_request(list(dims))
        opt_trees = build_mac_optimal_trees(list(dims))
        opt_mac = mac_min_cost(list(dims))
        opt_peaks = [tree_min_peak(req, t)[0] for t in opt_trees]
        opt_min_peak = min(opt_peaks)
        # all trees: mac and min peak
        rows = []
        from matrix_chain_planner.chain import iter_split_trees, tree_macs
        for t in iter_split_trees(n):
            pk, mask = tree_min_peak(req, t)
            rows.append((tree_macs(list(dims), t), pk, render_parenthesization(t)))
        # candidates with strictly larger mac but lower peak than opt_min_peak
        better = [r for r in rows if r[0] > opt_mac and r[1] < opt_min_peak]
        if better:
            found.append((list(dims), opt_mac, opt_min_peak, opt_peaks, sorted(better, key=lambda x: (x[0], x[1]))[:3], rows))
    found.sort(key=lambda f: (f[2] - min(r[1] for r in f[5] if r[0] > f[1])), reverse=True)
    for f in found[:max_results]:
        dims, opt_mac, opt_peak, opt_peaks, better, rows = f
        print("DIMS", dims, "opt_mac", opt_mac, "opt_tree_min_peak", opt_peak, "all opt peaks", opt_peaks)
        for b in better:
            print("   alternative mac=%d peak=%d %s" % b)
        print("   all trees:")
        for mac, pk, pstr in sorted(rows, key=lambda x: (x[0], x[1])):
            flag = "OPT" if mac == opt_mac else "   "
            print(f"     {flag} mac={mac:4d} peak={pk:4d} {pstr}")
        print()
    print("total trap dims found:", len(found))


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    scan(n=n)
