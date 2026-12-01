"""Property tests on deterministic synthetic graphs plus determinism checks.

The generator builds only valid DAGs with acyclic-ish rule catalogs, so every
run must terminate and every reported feasible plan must independently
validate and satisfy cost/count/bound invariants.
"""

import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from privacy_precheck import precheck, validate_plan
from privacy_precheck.model import PrecheckRequest

import fixtures as fx


def build_random_request(seed: int) -> PrecheckRequest:
    rng = random.Random(seed)
    n_inputs = rng.randint(2, 4)
    nodes = []
    input_ids = []
    for i in range(n_inputs):
        nid = f"in{i}"
        level = rng.choice([2, 3, 4])
        exp = rng.choice([10, 12])
        nodes.append(fx.ct(nid, level, exp, rng.choice([0.5, 1.0, 2.0, 3.0]),
                           rng.choice([0.0, 0.001, 0.01])))
        input_ids.append(nid)

    n_ops = rng.randint(1, 4)
    op_ids = []
    all_ids = list(input_ids)
    for k in range(n_ops):
        kind = rng.choice(["add", "mul", "add", "mul"])
        # Reference two earlier nodes (allow the same node twice).
        p1 = rng.choice(all_ids)
        p2 = rng.choice(all_ids)
        nid = f"op{k}"
        nodes.append(fx.add(nid, p1, p2) if kind == "add" else fx.mul(nid, p1, p2))
        op_ids.append(nid)
        all_ids.append(nid)

    outputs = rng.sample(all_ids, k=rng.randint(1, min(2, len(all_ids))))

    down_rules = [fx.down(f"d{l}{l-1}", l, l - 1, rng.choice([1.0, 2.0, 4.0]))
                  for l in (2, 3, 4)]
    scale_rules = [
        fx.scale("s10_12_l3", 3, 12, rng.choice([1.0, 2.0]), from_exp=10,
                 round_half=0.0),
        fx.scale("s10_12_l4", 4, 12, rng.choice([1.0, 2.0]), from_exp=10,
                 round_half=0.0),
    ]
    tol_choice = rng.choice([0.001, 0.01, 0.05, 1.0, None])
    tolerance = None if tol_choice is None else {o: tol_choice for o in outputs}

    return fx.request(
        nodes, outputs, fx.rules(down=down_rules, scale=scale_rules),
        tolerance=tolerance, max_expansions=40000,
    )


class TestRandomProperties(unittest.TestCase):
    def test_seeded_graphs_satisfy_invariants(self):
        for seed in range(30):
            with self.subTest(seed=seed):
                req = build_random_request(seed)
                res = precheck(req)
                # Result must be JSON serialisable in all cases.
                json.dumps(res.to_dict(), allow_nan=False)

                if res.feasible:
                    plan = res.plan
                    self.assertTrue(plan.valid, msg=plan.validation_errors)
                    self.assertEqual(validate_plan(req, plan), [])
                    n_transform = sum(1 for s in plan.steps if s.transform)
                    self.assertEqual(plan.transform_count, n_transform)
                    cost_sum = sum(s.cost for s in plan.steps if s.transform)
                    self.assertAlmostEqual(plan.cost, cost_sum, places=9)
                    for out in req.graph.outputs:
                        b = plan.output_bounds[out]
                        self.assertIsNotNone(b)
                        tol = req.tolerance_for(out)
                        if tol is not None:
                            self.assertLessEqual(
                                b.error_bound, tol + 1e-10 * max(1.0, tol))
                        self.assertGreaterEqual(b.value_bound, 0.0)
                        self.assertGreaterEqual(b.error_bound, 0.0)
                else:
                    self.assertIsNotNone(res.failure)
                    self.assertIn(res.failure.reason, {
                        "precision_exceeded", "alignment_unreachable",
                        "level_floor_exhausted", "search_budget_exhausted",
                        "no_legal_plan", "invalid_request",
                        "internal_validation_failure",
                    })
                    self.assertTrue(res.failure.checks)
                    self.assertTrue(res.failure.first_exhausted)
                    # A best-effort trace, when present, is a concrete plan with
                    # ordered steps (its validation errors explain the miss).
                    bep = res.failure.best_effort_plan
                    if bep is not None:
                        self.assertGreaterEqual(len(bep.steps), 1)

    def test_determinism(self):
        for builder in (fx.shared_fork_request, fx.fork_branches_request,
                        fx.ten_node_request):
            r1 = precheck(builder()).to_dict()
            r2 = precheck(builder()).to_dict()
            self.assertEqual(r1["feasible"], r2["feasible"])
            self.assertEqual(json.dumps(r1["plan"], sort_keys=True),
                             json.dumps(r2["plan"], sort_keys=True))


if __name__ == "__main__":
    unittest.main()
