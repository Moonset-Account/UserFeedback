"""Differential tests against an independent brute-force enumerator.

For many small random instances we enumerate *every* mapping combination with
``itertools.product`` and a separately written evaluation path, then compare:

* feasibility / optimal dropped-level count with ``solve_dict``;
* the canonical lexicographically-smallest optimal choice tuple;
* feasibility of the mapping returned by the solver when re-evaluated by the
  brute-force path.

This also exercises the monotonicity pruning inside the DFS: if the prune ever
discarded an optimal assignment, the comparison would fail.
"""

import itertools
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grid_privacy import (  # noqa: E402
    SolveConfig,
    build_dataset,
    published_cell_distance,
    solve_dict,
)

EPS = 1e-9


def brute_force(payload):
    """Independent exhaustive evaluator.

    Returns ``(min_cost, canonical_choices)`` where ``canonical_choices`` is
    the lexicographically smallest tuple of chain-choice indices among all
    feasible minimum-cost assignments, or ``(None, None)`` if infeasible.
    """
    ds = build_dataset(payload)
    cfg = SolveConfig.from_payload(payload)
    h = ds.hierarchy
    active = sorted({c for t in ds.trips for c in t.cells})
    chains = [h.chain(c) for c in active]
    costs = [
        tuple(h.dropped_levels(active[i], node) for node in chains[i])
        for i in range(len(active))
    ]

    orig_len = []
    for trip in ds.trips:
        if trip.length is not None:
            orig_len.append(float(trip.length))
        else:
            orig_len.append(
                sum(ds.distances.dist(a, b)
                    for a, b in zip(trip.cells, trip.cells[1:]))
            )

    def evaluate(choices):
        seqs = []
        lens = []
        for ti, trip in enumerate(ds.trips):
            # Map each record through its cell's choice, then merge repeats.
            mapped_nodes = []
            for cell in trip.cells:
                ci = active.index(cell)
                mapped_nodes.append(chains[ci][choices[ci]])
            seq = []
            prev = None
            for node in mapped_nodes:
                if node != prev:
                    seq.append(node)
                    prev = node
            seqs.append(tuple(seq))
            lens.append(
                sum(published_cell_distance(ds, a, b)
                    for a, b in zip(seq, seq[1:]))
            )
        error_ok = all(
            abs(lens[t] - orig_len[t])
            <= cfg.allowed_deviation(orig_len[t]) + EPS * max(
                1.0, abs(lens[t]), abs(orig_len[t]))
            for t in range(len(ds.trips))
        )
        classes = {}
        for t, seq in enumerate(seqs):
            classes.setdefault(seq, set()).add(ds.trips[t].participant)
        anon_ok = all(len(ps) >= cfg.k for ps in classes.values())
        cost = sum(costs[i][choices[i]] for i in range(len(active)))
        return error_ok and anon_ok, cost

    best_cost = None
    best_choices = None
    domains = [range(len(ch)) for ch in chains]
    for choices in itertools.product(*domains):
        ok, cost = evaluate(choices)
        if not ok:
            continue
        if best_cost is None or cost < best_cost or (
            cost == best_cost and choices < best_choices
        ):
            best_cost = cost
            best_choices = tuple(choices)
    return best_cost, best_choices, active, chains


def random_instance(rng):
    n_leaves = rng.randint(1, 6)
    leaves = [f"L{i}" for i in range(n_leaves)]
    rng.shuffle(leaves)
    n_parents = rng.randint(1, min(3, n_leaves))
    nodes = [{"id": "R", "parent": None}]
    parent_ids = [f"P{p}" for p in range(n_parents)]
    for pid in parent_ids:
        nodes.append({"id": pid, "parent": "R"})
    # Distribute leaves round-robin so every parent exists with children.
    for i, lid in enumerate(leaves):
        nodes.append({"id": lid, "parent": parent_ids[i % n_parents]})

    edges = []
    # Connected spanning chain over the leaves.
    ordered = list(leaves)
    rng.shuffle(ordered)
    for a, b in zip(ordered, ordered[1:]):
        edges.append({"u": a, "v": b, "w": round(rng.uniform(0.5, 3.0), 3)})
    if not edges:
        # Single original cell: a zero self-link keeps the distance table valid.
        edges.append({"u": leaves[0], "v": leaves[0], "w": 0.0})
    if n_leaves >= 2:
        for _ in range(rng.randint(0, n_leaves)):
            a, b = rng.sample(leaves, 2)
            edges.append({"u": a, "v": b, "w": round(rng.uniform(0.5, 4.0), 3)})

    n_people = rng.randint(1, 3)
    n_trips = rng.randint(1, 5)
    trajectories = []
    for ti in range(n_trips):
        length = rng.randint(1, 4)
        cells = [rng.choice(leaves) for _ in range(length)]
        trajectories.append({
            "trip_id": f"t{ti}",
            "participant": f"p{rng.randrange(n_people)}",
            "cells": cells,
        })

    k = rng.randint(1, 4)
    if rng.random() < 0.7:
        tol = rng.choice([0.0, 0.2, 0.5, 1.0, 2.0, 5.0, 20.0])
        tolerance = tol
    else:
        tolerance = {
            "absolute": rng.choice([0.0, 0.5, 1.0]),
            "relative": rng.choice([0.0, 0.1, 0.25, 0.5]),
        }
    return {
        "name": "random-diff",
        "hierarchy": {"nodes": nodes},
        "walk_edges": edges,
        "trajectories": trajectories,
        "k": k,
        "error_tolerance": tolerance,
    }


class DifferentialTests(unittest.TestCase):
    def test_random_instances_match_brute_force(self):
        rng = random.Random(20261205)
        n_cases = 80
        for case_no in range(n_cases):
            payload = random_instance(rng)
            with self.subTest(case=case_no):
                brute_cost, brute_choices, active, chains = brute_force(payload)
                result = solve_dict(payload)

                if brute_cost is None:
                    self.assertEqual(
                        result["status"], "infeasible",
                        msg=f"case {case_no}: brute found no solution but solver "
                            f"returned {result['status']}: {result.get('reason')}",
                    )
                    continue

                self.assertEqual(result["status"], "optimal",
                                 msg=f"case {case_no}: {result.get('reason')}")
                self.assertEqual(
                    result["objective"]["dropped_levels"], brute_cost,
                    msg=f"case {case_no}: solver cost "
                        f"{result['objective']['dropped_levels']} != brute {brute_cost}",
                )

                # Canonical tie-break: solver mapping must equal the lex-smallest
                # optimal choice-index tuple in sorted-active-cell order.
                solver_choices = tuple(
                    chains[i].index(result["mapping"][active[i]])
                    for i in range(len(active))
                )
                self.assertEqual(
                    solver_choices, brute_choices,
                    msg=f"case {case_no}: canonical choices {solver_choices} != "
                        f"brute {brute_choices} (mapping={result['mapping']})",
                )

                # Re-evaluate the solver's own mapping through the brute path:
                # it must be feasible and attain the reported cost.
                ds = build_dataset(payload)
                cfg = SolveConfig.from_payload(payload)
                h = ds.hierarchy
                # Reuse brute_force's evaluator by checking the single choice.
                self._assert_mapping_feasible(ds, cfg, active, chains,
                                              solver_choices, brute_cost)

    def _assert_mapping_feasible(self, ds, cfg, active, chains, choices, expected_cost):
        h = ds.hierarchy
        orig_len = [
            t.length if t.length is not None
            else sum(ds.distances.dist(a, b)
                     for a, b in zip(t.cells, t.cells[1:]))
            for t in ds.trips
        ]
        classes = {}
        for ti, trip in enumerate(ds.trips):
            nodes = [chains[active.index(c)][choices[active.index(c)]]
                     for c in trip.cells]
            seq = []
            prev = None
            for node in nodes:
                if node != prev:
                    seq.append(node)
                    prev = node
            seq = tuple(seq)
            pub = sum(published_cell_distance(ds, a, b)
                      for a, b in zip(seq, seq[1:]))
            self.assertTrue(
                abs(pub - orig_len[ti])
                <= cfg.allowed_deviation(orig_len[ti]) + EPS,
                msg=f"solver mapping fails error for trip {trip.trip_id}: "
                    f"pub={pub} orig={orig_len[ti]} tol="
                    f"{cfg.allowed_deviation(orig_len[ti])}",
            )
            classes.setdefault(seq, set()).add(trip.participant)
        for seq, people in classes.items():
            self.assertGreaterEqual(len(people), cfg.k,
                                    msg=f"class {seq} has {len(people)} < k={cfg.k}")
        cost = sum(h.dropped_levels(active[i], chains[i][choices[i]])
                   for i in range(len(active)))
        self.assertEqual(cost, expected_cost)

    def test_published_length_monotone_under_coarsening(self):
        """The pruning argument: coarsening mappings never increases length."""
        rng = random.Random(424242)
        for _ in range(30):
            payload = random_instance(rng)
            ds = build_dataset(payload)
            active = sorted({c for t in ds.trips for c in t.cells})
            chains = [ds.hierarchy.chain(c) for c in active]
            fine = [rng.randrange(len(ch)) for ch in chains]
            coarse = [min(len(ch) - 1, j + rng.randint(0, len(ch) - 1 - j))
                      for j, ch in zip(fine, chains)]
            for trip in ds.trips:
                def length(choices):
                    nodes = [chains[active.index(c)][choices[active.index(c)]]
                             for c in trip.cells]
                    seq = []
                    prev = None
                    for node in nodes:
                        if node != prev:
                            seq.append(node)
                            prev = node
                    return sum(published_cell_distance(ds, a, b)
                               for a, b in zip(seq, seq[1:]))
                lf = length(fine)
                lc = length(coarse)
                self.assertLessEqual(
                    lc, lf + 1e-9,
                    msg=f"monotonicity violated: coarse={lc} fine={lf}",
                )


if __name__ == "__main__":
    unittest.main()
