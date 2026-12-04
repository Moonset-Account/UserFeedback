#!/usr/bin/env python3
"""Local synthetic-data validation for the grid_privacy package.

This script is part of the workspace's verification evidence. It does NOT use
the network or any third-party package; it only exercises the local
implementation with synthetic data.

It runs three groups of checks:

A. Hand-computed headline scenarios from the problem statement
   (normal optimum, exact error boundary, stay-split counting, first-time
   same-class merging, the twelve-active-cell bound).
B. An extended differential campaign (300 random instances, seed 777) against
   the independent itertools brute-force oracle living in
   tests/test_differential.py.
C. A performance sanity check at the 12-active-cell bound on a deeper
   hierarchy (four mapping choices per cell).

It also writes examples/headline_case.json and examples/headline_result.json
so the CLI surface has a concrete reproducible artifact.

Exit code 0 iff every check passes.
"""

from __future__ import annotations

import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from grid_privacy import solve_dict  # noqa: E402
from test_differential import brute_force, random_instance  # noqa: E402

FAILURES: list[str] = []
PASSES = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSES
    if condition:
        PASSES += 1
        print(f"  [PASS] {name}" + (f"  ({detail})" if detail else ""))
    else:
        FAILURES.append(name)
        print(f"  [FAIL] {name}" + (f"  ({detail})" if detail else ""))


def headline_payload(tolerance=1.0):
    return {
        "name": "headline-first-time-same-class",
        "hierarchy": {"nodes": [
            {"id": "R", "parent": None},
            {"id": "A", "parent": "R"},
            {"id": "B", "parent": "R"},
            {"id": "a1", "parent": "A"},
            {"id": "a2", "parent": "A"},
            {"id": "b1", "parent": "B"},
            {"id": "b2", "parent": "B"},
        ]},
        "walk_edges": [
            {"u": "a1", "v": "a2", "w": 1.0},
            {"u": "a2", "v": "b1", "w": 1.0},
            {"u": "b1", "v": "b2", "w": 1.0},
        ],
        "trajectories": [
            {"trip_id": "T1", "participant": "p1", "cells": ["a1", "b1"]},
            {"trip_id": "T2", "participant": "p2",
             "cells": ["a2", "a2", "b2", "b2", "b2"]},
        ],
        "k": 2,
        "error_tolerance": tolerance,
    }


def group_a_headline() -> None:
    print("\n== A. Hand-computed headline scenarios ==")

    case = headline_payload(1.0)
    t0 = time.perf_counter()
    res = solve_dict(case)
    dt = time.perf_counter() - t0
    check("A1 headline merge is optimal", res["status"] == "optimal",
          f"{dt * 1000:.1f} ms")
    check("A2 minimum dropped levels = 4",
          res["objective"]["dropped_levels"] == 4,
          f"got {res['objective']['dropped_levels']}")
    check("A3 canonical parent mapping",
          res["mapping"] == {"a1": "A", "a2": "A", "b1": "B", "b2": "B"},
          json.dumps(res["mapping"], ensure_ascii=False, sort_keys=True))
    cls = res["classes"]
    check("A4 exactly one published class", len(cls) == 1)
    check("A5 merged class has two distinct participants",
          len(cls) == 1 and cls[0]["participant_count"] == 2
          and sorted(cls[0]["participants"]) == ["p1", "p2"])
    reports = {t["trip_id"]: t for t in res["published_trajectories"]}
    check("A6 both published sequences are [A, B] after merging repeats",
          reports["T1"]["published_cells"] == ["A", "B"]
          and reports["T2"]["published_cells"] == ["A", "B"])
    check("A7 original lengths 2 / published estimate 1 (error exactly 1)",
          abs(reports["T1"]["original_length"] - 2.0) < 1e-9
          and abs(reports["T2"]["original_length"] - 2.0) < 1e-9
          and abs(reports["T1"]["estimated_length"] - 1.0) < 1e-9
          and abs(reports["T2"]["estimated_length"] - 1.0) < 1e-9)
    check("A8 all per-trip errors and k constraints reported satisfied",
          res["global"]["all_per_trip_errors_ok"]
          and res["global"]["all_classes_satisfy_k"])

    tight = solve_dict(headline_payload(0.999))
    check("A9 tolerance 0.999 makes the boundary case infeasible",
          tight["status"] == "infeasible"
          and "no_mapping_satisfies_constraints" in (tight["reason"] or ""),
          tight.get("reason", ""))

    over_k = solve_dict(headline_payload(100.0) | {"k": 3})
    check("A10 k > total participants is immediately infeasible",
          over_k["status"] == "infeasible"
          and "participant_threshold_unreachable" in (over_k["reason"] or ""))

    # Stay split into three records -> one person, forced root merge cost 6.
    stay = {
        "hierarchy": case["hierarchy"],
        "walk_edges": case["walk_edges"],
        "k": 2,
        "error_tolerance": 100,
        "records": [
            {"participant": "p1", "trip_id": "stay", "cell": "a1"},
            {"participant": "p1", "trip_id": "stay", "cell": "a1"},
            {"participant": "p1", "trip_id": "stay", "cell": "a1"},
            {"participant": "p2", "trip_id": "walk", "cell": "a2"},
            {"participant": "p2", "trip_id": "walk", "cell": "b1"},
        ],
    }
    rs = solve_dict(stay)
    check("A11 three stay records still count as one person + root merge",
          rs["status"] == "optimal"
          and rs["objective"]["dropped_levels"] == 6
          and rs["mapping"] == {"a1": "R", "a2": "R", "b1": "R"}
          and rs["classes"][0]["participant_count"] == 2,
          f"cost={rs['objective']['dropped_levels']}")

    # Write reproducible CLI artifacts.
    ex_dir = os.path.join(ROOT, "examples")
    os.makedirs(ex_dir, exist_ok=True)
    with open(os.path.join(ex_dir, "headline_case.json"), "w",
              encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    with open(os.path.join(ex_dir, "headline_result.json"), "w",
              encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    check("A12 example artifacts written to examples/",
          os.path.isfile(os.path.join(ex_dir, "headline_case.json"))
          and os.path.isfile(os.path.join(ex_dir, "headline_result.json")))


def group_b_differential() -> None:
    print("\n== B. Extended differential campaign (300 random cases, seed 777) ==")
    rng = random.Random(777)
    n = 300
    feasible = 0
    infeasible = 0
    max_cells = 0
    t0 = time.perf_counter()
    for i in range(n):
        payload = random_instance(rng)
        n_active = len({c for t in payload["trajectories"] for c in t["cells"]})
        max_cells = max(max_cells, n_active)
        brute_cost, brute_choices, active, chains = brute_force(payload)
        res = solve_dict(payload)
        if brute_cost is None:
            infeasible += 1
            ok = res["status"] == "infeasible"
            detail = f"case {i}: expected infeasible, got {res['status']}"
        else:
            feasible += 1
            solver_choices = tuple(
                chains[j].index(res["mapping"][active[j]])
                for j in range(len(active))
            ) if res["status"] == "optimal" else None
            ok = (
                res["status"] == "optimal"
                and res["objective"]["dropped_levels"] == brute_cost
                and solver_choices == brute_choices
            )
            detail = (f"case {i}: cost={res['objective']['dropped_levels']} "
                      f"brute={brute_cost}")
        if not ok:
            check(f"B{i:03d} differential", False, detail)
            if len(FAILURES) > 5:
                break
    dt = time.perf_counter() - t0
    check(f"B-all {n} random cases match brute-force oracle",
          not any(f.startswith("B") for f in FAILURES),
          f"feasible={feasible} infeasible={infeasible} max_active={max_cells} "
          f"elapsed={dt:.2f}s")


def _tree_with_parents(n_parents: int, leaves_per_parent: int, depth: int):
    """Build R -> (optional intermediate levels) -> parents -> leaves.

    depth=2 gives R -> parent -> leaf (each leaf has 3 choices incl. self);
    depth=3 gives R -> group -> parent -> leaf (4 choices).
    """
    nodes = [{"id": "R", "parent": None}]
    leaves = []
    if depth == 2:
        for p in range(n_parents):
            pid = f"P{p}"
            nodes.append({"id": pid, "parent": "R"})
            for k in range(leaves_per_parent):
                lid = f"{pid}L{k}"
                nodes.append({"id": lid, "parent": pid})
                leaves.append(lid)
    else:
        for g in range(n_parents // 2):
            gid = f"G{g}"
            nodes.append({"id": gid, "parent": "R"})
            for p in range(2):
                pid = f"{gid}P{p}"
                nodes.append({"id": pid, "parent": gid})
                for k in range(leaves_per_parent):
                    lid = f"{pid}L{k}"
                    nodes.append({"id": lid, "parent": pid})
                    leaves.append(lid)
    return nodes, leaves


def group_c_bound_performance() -> None:
    print("\n== C. Twelve-active-cell bound / hierarchy-depth checks ==")

    # C1: 12 leaves, 6 parents, R->P->leaf (3 choices per cell). Two trips take
    # the two sibling leaves of every parent in the same parent order; mapping
    # each leaf to its parent (12 dropped levels) aligns the two sequences.
    nodes3, leaves3 = _tree_with_parents(6, 2, depth=2)
    assert len(leaves3) == 12
    edges3 = [{"u": leaves3[i], "v": leaves3[(i + 1) % 12], "w": 1.0}
              for i in range(12)]
    payload3 = {
        "name": "deep3-12-aligned",
        "hierarchy": {"nodes": nodes3},
        "walk_edges": edges3,
        "trajectories": [
            {"trip_id": "A", "participant": "p1",
             "cells": [leaves3[2 * j] for j in range(6)]},
            {"trip_id": "B", "participant": "p2",
             "cells": [leaves3[2 * j + 1] for j in range(6)]},
        ],
        "k": 2,
        "error_tolerance": 10_000,
    }
    t0 = time.perf_counter()
    r3 = solve_dict(payload3)
    dt3 = time.perf_counter() - t0
    check("C1 12 cells x 3 choices deep tree -> optimal cost 12",
          r3["status"] == "optimal"
          and r3["objective"]["dropped_levels"] == 12
          and all(v.startswith("P") for v in r3["mapping"].values()),
          f"nodes={r3['search']['nodes_visited']} "
          f"leaves={r3['search']['leaves_evaluated']} elapsed={dt3:.3f}s")
    check("C2 deep-3 result satisfies all constraints",
          r3["global"]["all_per_trip_errors_ok"]
          and r3["global"]["all_classes_satisfy_k"]
          and len(r3["classes"]) == 1)
    check("C3 deep-3 bound case completes under 30s", dt3 < 30.0, f"{dt3:.3f}s")

    # C4: shallow ring, 12 direct children of R (2 choices each); disjoint
    # leaf sets can only form one class when every cell maps to R (cost 12).
    ring_nodes = [{"id": "R", "parent": None}] + [
        {"id": f"c{i}", "parent": "R"} for i in range(12)]
    ring_edges = [{"u": f"c{i}", "v": f"c{(i + 1) % 12}", "w": 1.0}
                  for i in range(12)]
    ring = {
        "hierarchy": {"nodes": ring_nodes},
        "walk_edges": ring_edges,
        "trajectories": [
            {"trip_id": "a", "participant": "p1",
             "cells": [f"c{i}" for i in range(6)]},
            {"trip_id": "b", "participant": "p2",
             "cells": [f"c{i}" for i in range(6, 12)]},
        ],
        "k": 2, "error_tolerance": 10_000,
    }
    t0 = time.perf_counter()
    rr = solve_dict(ring)
    dt = time.perf_counter() - t0
    check("C4 12-cell shallow ring forces all-root cost 12",
          rr["status"] == "optimal"
          and rr["objective"]["dropped_levels"] == 12
          and all(v == "R" for v in rr["mapping"].values()),
          f"elapsed={dt * 1000:.1f} ms leaves={rr['search']['leaves_evaluated']}")
    check("C5 shallow ring completes under 5s", dt < 5.0, f"{dt:.3f}s")

    # C6 (extended stress, measured): 12 leaves with a 4-choice domain
    # R->G->P->leaf and the same sibling-alignment structure. The exact
    # branch-and-bound explores several million assignments; this check only
    # asserts correctness and a generous wall-clock envelope so the validation
    # run stays bounded. The unit/differential suites cover correctness at
    # smaller domains exhaustively.
    nodes4, leaves4 = _tree_with_parents(6, 2, depth=3)
    assert len(leaves4) == 12
    edges4 = [{"u": leaves4[i], "v": leaves4[(i + 1) % 12], "w": 1.0}
              for i in range(12)]
    payload4 = {
        "name": "deep4-12-aligned-extended",
        "hierarchy": {"nodes": nodes4},
        "walk_edges": edges4,
        "trajectories": [
            {"trip_id": "A", "participant": "p1",
             "cells": [leaves4[2 * j] for j in range(6)]},
            {"trip_id": "B", "participant": "p2",
             "cells": [leaves4[2 * j + 1] for j in range(6)]},
        ],
        "k": 2,
        "error_tolerance": 10_000,
    }
    t0 = time.perf_counter()
    r4 = solve_dict(payload4)
    dt4 = time.perf_counter() - t0
    check("C6 extended 12x4 deep alignment -> optimal cost 12",
          r4["status"] == "optimal"
          and r4["objective"]["dropped_levels"] == 12,
          f"leaves={r4['search']['leaves_evaluated']} elapsed={dt4:.1f}s "
          f"(measured stress; exact exhaustive engine)")
    check("C7 extended stress completes under 240s", dt4 < 240.0, f"{dt4:.1f}s")


def main() -> int:
    print("grid_privacy synthetic validation (Python %s)" % sys.version.split()[0])
    group_a_headline()
    group_b_differential()
    group_c_bound_performance()
    print(f"\n== Summary: {PASSES} checks passed, {len(FAILURES)} failed ==")
    if FAILURES:
        print("FAILURES:", "; ".join(FAILURES))
        return 1
    print("ALL SYNTHETIC VALIDATION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
