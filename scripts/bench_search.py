#!/usr/bin/env python3
"""Benchmark the branch-and-bound solver on 12-cell deep hierarchies."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grid_privacy import solve_dict  # noqa: E402


def deep_tree():
    nodes = [{"id": "R", "parent": None}]
    leaves = []
    for g in range(3):
        gid = f"G{g}"
        nodes.append({"id": gid, "parent": "R"})
        for p in range(2):
            pid = f"{gid}P{p}"
            nodes.append({"id": pid, "parent": gid})
            for k in range(2):
                lid = f"{pid}L{k}"
                nodes.append({"id": lid, "parent": pid})
                leaves.append(lid)
    return nodes, leaves


def c_cheap_aligned():
    """Each of 6 sub-parents has exactly two leaves; the two trips take the
    two different leaves of every sub-parent in the same parent order, so
    mapping all 12 leaves to their immediate sub-parent (cost 12) aligns."""
    nodes, leaves = deep_tree()
    trip_a = [leaves[2 * j] for j in range(6)]
    trip_b = [leaves[2 * j + 1] for j in range(6)]
    edges = [{"u": leaves[i], "v": leaves[(i + 1) % len(leaves)], "w": 1.0}
             for i in range(len(leaves))]
    return {
        "hierarchy": {"nodes": nodes}, "walk_edges": edges,
        "trajectories": [
            {"trip_id": "A", "participant": "p1", "cells": trip_a},
            {"trip_id": "B", "participant": "p2", "cells": trip_b},
        ],
        "k": 2, "error_tolerance": 10_000,
    }


def c_shallow_ring():
    nodes = [{"id": "R", "parent": None}] + [
        {"id": f"c{i}", "parent": "R"} for i in range(12)]
    edges = [{"u": f"c{i}", "v": f"c{(i + 1) % 12}", "w": 1.0}
             for i in range(12)]
    return {
        "hierarchy": {"nodes": nodes}, "walk_edges": edges,
        "trajectories": [
            {"trip_id": "a", "participant": "p1",
             "cells": [f"c{i}" for i in range(6)]},
            {"trip_id": "b", "participant": "p2",
             "cells": [f"c{i}" for i in range(6, 12)]},
        ],
        "k": 2, "error_tolerance": 10_000,
    }


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "cheap"
    payload = {"cheap": c_cheap_aligned, "ring": c_shallow_ring}[which]()
    t0 = time.perf_counter()
    res = solve_dict(payload)
    dt = time.perf_counter() - t0
    print(f"{which}: status={res['status']} cost={res.get('objective', {}).get('dropped_levels')} "
          f"nodes={res['search']['nodes_visited']} leaves={res['search']['leaves_evaluated']} "
          f"elapsed={dt:.3f}s", flush=True)
    if res["status"] == "optimal":
        print("  mapping:", res["mapping"], flush=True)


if __name__ == "__main__":
    main()
