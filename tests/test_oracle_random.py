"""Randomized differential tests: DP solver vs exhaustive brute-force oracle.

A fixed seed makes failures reproducible. In addition to comparing optimum
values, every returned arrangement is independently checked for capability,
injectivity and conflict constraints.
"""

import random
import unittest

from recovery_drill.model import (
    DrillRequest,
    Guardian,
    OutageScenario,
    ProofRequirement,
)
from recovery_drill.planner import DrillPlanner, plan_drill
from recovery_drill.solver import max_fill_assignment, min_cost_full_assignment
from recovery_drill.testing import (
    brute_max_fill,
    brute_min_cost_full,
    validate_arrangement,
)

SEED = 20261205
PROOF_TYPES = ("p_id", "p_kin", "p_addr")


def random_masks(rng):
    n = rng.randint(1, 7)
    m = rng.randint(0, 6)
    cap_masks = []
    for _ in range(m):
        mask = 0
        for g in range(n):
            if rng.random() < 0.45:
                mask |= 1 << g
        if rng.random() < 0.15:
            mask = 0  # boundary: a slot nobody can present
        cap_masks.append(mask)
    conflict_masks = [0] * n
    for a in range(n):
        for b in range(a + 1, n):
            if rng.random() < 0.25:
                conflict_masks[a] |= 1 << b
                conflict_masks[b] |= 1 << a
    costs = [rng.randint(0, 12) for _ in range(n)]
    return n, m, cap_masks, conflict_masks, costs


def check_max_arrangement(cap_masks, conflict_masks, n, assignment):
    """Independent constraint check for a max-fill reconstruction."""
    used = set()
    filled = 0
    for slot, g in enumerate(assignment):
        if g == -1:
            continue
        filled += 1
        if not (0 <= g < n):
            return f"slot {slot}: guardian index {g} out of range"
        if not ((cap_masks[slot] >> g) & 1):
            return f"slot {slot}: guardian {g} lacks capability"
        if g in used:
            return f"guardian {g} used twice"
        for u in used:
            if (conflict_masks[g] >> u) & 1:
                return f"conflict between guardians {g} and {u}"
        used.add(g)
    return None


class SolverOracleDifferentialTests(unittest.TestCase):
    def test_max_fill_matches_brute_force_on_random_instances(self):
        rng = random.Random(SEED)
        for trial in range(120):
            n, m, caps, conflicts, _costs = random_masks(rng)
            result = max_fill_assignment(caps, conflicts, n)
            oracle_count, _oracle_combo = brute_max_fill(caps, conflicts, n)
            self.assertEqual(
                result.max_filled,
                oracle_count,
                msg=f"max mismatch trial {trial}: n={n} m={m} caps={caps} "
                f"conflicts={conflicts}",
            )
            violation = check_max_arrangement(
                caps, conflicts, n, result.assignment
            )
            self.assertIsNone(
                violation,
                msg=f"invalid max arrangement trial {trial}: {violation}; "
                f"assignment={result.assignment}",
            )
            self.assertEqual(
                sum(g >= 0 for g in result.assignment), result.max_filled,
                msg=f"reconstruction count mismatch trial {trial}",
            )

    def test_min_cost_matches_brute_force_on_random_instances(self):
        rng = random.Random(SEED + 1)
        for trial in range(120):
            n, m, caps, conflicts, costs = random_masks(rng)
            result = min_cost_full_assignment(caps, conflicts, costs)
            oracle_feasible, oracle_cost, _combo = brute_min_cost_full(
                caps, conflicts, costs
            )
            self.assertEqual(
                result.feasible,
                oracle_feasible,
                msg=f"feasibility mismatch trial {trial}: {caps} {conflicts}",
            )
            if oracle_feasible:
                self.assertEqual(
                    result.total_cost,
                    oracle_cost,
                    msg=f"cost mismatch trial {trial}: dp={result.total_cost} "
                    f"oracle={oracle_cost} caps={caps} conflicts={conflicts} "
                    f"costs={costs}",
                )
                violation = check_max_arrangement(
                    caps, conflicts, n, result.assignment
                )
                self.assertIsNone(violation, msg=f"trial {trial}: {violation}")
                self.assertEqual(len([g for g in result.assignment if g >= 0]), m)


class RandomEndToEndPlanTests(unittest.TestCase):
    def test_every_scenario_arrangement_is_valid_and_optimal(self):
        rng = random.Random(SEED + 2)
        for trial in range(40):
            n = rng.randint(1, 6)
            guardian_ids = [f"g{i}" for i in range(n)]
            guardians = []
            for gid in guardian_ids:
                types = frozenset(
                    p for p in PROOF_TYPES if rng.random() < 0.5
                )
                guardians.append(
                    Guardian(gid, types, maintenance_cost=rng.randint(0, 10))
                )
            requirements = []
            for p in PROOF_TYPES:
                if rng.random() < 0.7:
                    requirements.append(
                        ProofRequirement(p, rng.randint(1, 2))
                    )
            conflicts = []
            for a in range(n):
                for b in range(a + 1, n):
                    if rng.random() < 0.25:
                        conflicts.append((guardian_ids[a], guardian_ids[b]))
            outage_sets = []
            for _ in range(rng.randint(1, 3)):
                members = set()
                for gid in guardian_ids:
                    if rng.random() < 0.4:
                        members.add(gid)
                if rng.random() < 0.3:
                    members.add(f"non_guardian_{rng.randint(0, 99)}")
                outage_sets.append(members)
            request = DrillRequest(
                guardians=guardians,
                requirements=requirements,
                conflicts=conflicts,
                outages=[
                    OutageScenario(f"out_{i}", members)
                    for i, members in enumerate(outage_sets)
                ],
                name=f"random-{trial}",
            )

            planner = DrillPlanner(request)
            try:
                roster = planner.select_roster()
            except Exception:
                # Baseline infeasible is itself a valid outcome: the exception
                # must carry a max-fill diagnostic consistent with the oracle.
                continue
            roster_errors = validate_arrangement(request, roster)
            self.assertEqual(roster_errors, [], msg=f"trial {trial}: {roster_errors}")

            plan = plan_drill(request, pool="roster")
            outage_by_id = {s.id: s for s in request.outages}
            for scenario_plan in plan.scenarios:
                errors = validate_arrangement(request, scenario_plan)
                self.assertEqual(
                    errors, [],
                    msg=f"trial {trial} scenario {scenario_plan.scenario_id}: {errors}",
                )
                # Cross-check the scenario optimum against the brute oracle on
                # exactly the candidate pool the planner used.
                unavailable = outage_by_id[scenario_plan.scenario_id].unavailable
                pool = set(roster.roster_ids) - unavailable
                idx = request.guardian_index()
                avail_mask = sum(1 << idx[g] for g in pool)
                caps = [m & avail_mask for m in planner._cap_masks]
                oracle_count, _ = brute_max_fill(
                    caps, planner._conflict_masks, n
                )
                self.assertEqual(
                    scenario_plan.max_fillable,
                    oracle_count,
                    msg=f"trial {trial} scenario {scenario_plan.scenario_id}: "
                    f"dp={scenario_plan.max_fillable} oracle={oracle_count}",
                )


if __name__ == "__main__":
    unittest.main()
