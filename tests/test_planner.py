"""Planner-level tests: roster optimization, per-outage assignments,
the max-fill fallback, pool semantics and error boundaries."""

import json
import unittest

from recovery_drill import (
    DrillInputError,
    DrillPlanner,
    RosterInfeasibleError,
    build_conflict_tie_request,
    build_drill_request,
    build_simple_request,
    plan_drill,
    select_min_cost_roster,
    solve_outage_scenario,
)
from recovery_drill.model import (
    DrillRequest,
    Guardian,
    OutageScenario,
    ProofRequirement,
)
from recovery_drill.synthetic import PROOF_ADDR, PROOF_ID, PROOF_KIN
from recovery_drill.testing import validate_arrangement


class SimpleRosterTests(unittest.TestCase):
    def test_min_cost_roster_is_exact_and_documented(self):
        request = build_simple_request()
        roster = select_min_cost_roster(request)
        # b(id,5) + c(kin,5) + d(addr,7) = 17; a is more expensive everywhere.
        self.assertEqual(roster.roster_ids, ("b", "c", "d"))
        self.assertEqual(roster.total_maintenance_cost, 17)
        self.assertEqual(
            roster.assignments,
            {
                f"{PROOF_ID}#1": "b",
                f"{PROOF_KIN}#1": "c",
                f"{PROOF_ADDR}#1": "d",
            },
        )
        self.assertEqual(validate_arrangement(request, roster), [])

    def test_scenario_without_outage_hits_exact_roster(self):
        request = build_simple_request()
        plan = plan_drill(request)
        self.assertEqual(len(plan.scenarios), 1)
        result = plan.scenarios[0]  # s1 removes b
        self.assertFalse(result.feasible)
        self.assertEqual(result.max_fillable, 2)
        # b was the only id-capable roster member -> id position open.
        self.assertEqual(
            result.assignments,
            {f"{PROOF_KIN}#1": "c", f"{PROOF_ADDR}#1": "d"},
        )
        self.assertEqual(result.unavailable_guardian_ids, ("b",))
        self.assertEqual(validate_arrangement(request, result), [])


class ConflictTieTests(unittest.TestCase):
    def test_equal_cost_rosters_resolve_deterministically(self):
        request = build_conflict_tie_request()
        r1 = select_min_cost_roster(request)
        r2 = select_min_cost_roster(request)
        self.assertEqual(r1.assignments, r2.assignments)
        # Cheap b(5)+c(5) is forbidden by the b-c conflict; the optimum is 15
        # via either {a,b} or {a,c}. Deterministic earliest-slot tie break
        # picks guardian index 0 (a) for the first slot -> {a,c}.
        self.assertEqual(r1.total_maintenance_cost, 15)
        self.assertEqual(r1.roster_ids, ("a", "c"))
        self.assertEqual(
            r1.assignments,
            {f"{PROOF_ID}#1": "a", f"{PROOF_KIN}#1": "c"},
        )
        self.assertEqual(validate_arrangement(request, r1), [])


class RichInterleavingFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = build_drill_request()
        cls.plan_roster = plan_drill(cls.request, pool="roster")
        cls.plan_all = plan_drill(cls.request, pool="all")

    def test_roster_optimum_matches_hand_derived_value(self):
        roster = self.plan_roster.roster
        # Hand lower bound: id pair bob6+erin9=15 (bob/alice conflict),
        # kin pair heidi3+dave5=8 (carol/dave & grace/heidi conflicts),
        # addr frank4 -> 27, achieved by five distinct conflict-free guardians.
        self.assertEqual(
            roster.roster_ids, ("bob", "dave", "erin", "frank", "heidi")
        )
        self.assertEqual(roster.total_maintenance_cost, 27)
        self.assertEqual(
            roster.assignments,
            {
                f"{PROOF_ID}#1": "bob",
                f"{PROOF_ID}#2": "erin",
                f"{PROOF_KIN}#1": "dave",
                f"{PROOF_KIN}#2": "heidi",
                f"{PROOF_ADDR}#1": "frank",
            },
        )
        self.assertEqual(validate_arrangement(self.request, roster), [])

    def test_roster_pool_scenario_outage_bob(self):
        r = self.plan_roster.scenario("outage_bob")
        self.assertFalse(r.feasible)
        self.assertEqual((r.max_fillable, r.total_positions), (4, 5))
        self.assertEqual(
            r.assignments,
            {
                f"{PROOF_ID}#1": "erin",  # only id-capable roster member left
                f"{PROOF_KIN}#1": "dave",
                f"{PROOF_KIN}#2": "heidi",
                f"{PROOF_ADDR}#1": "frank",
            },
        )
        self.assertEqual(r.unavailable_guardian_ids, ("bob",))
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_roster_pool_scenario_conflict_pair_both_lost(self):
        r = self.plan_roster.scenario("outage_carol_dave")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 4)
        # dave (roster) lost; carol is not on the roster; only heidi covers
        # kin among the roster -> one kin slot stays open.
        self.assertEqual(
            r.assignments,
            {
                f"{PROOF_ID}#1": "bob",
                f"{PROOF_ID}#2": "erin",
                f"{PROOF_KIN}#1": "heidi",
                f"{PROOF_ADDR}#1": "frank",
            },
        )
        self.assertEqual(r.unavailable_guardian_ids, ("dave",))
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_roster_pool_scenario_flexible_and_cheap_kin_lost(self):
        r = self.plan_roster.scenario("outage_erin_heidi")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 3)
        self.assertEqual(
            r.assignments,
            {
                f"{PROOF_ID}#1": "bob",
                f"{PROOF_KIN}#1": "dave",
                f"{PROOF_ADDR}#1": "frank",
            },
        )
        self.assertEqual(r.unavailable_guardian_ids, ("erin", "heidi"))
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_roster_pool_scenario_cheap_trio_max_two(self):
        r = self.plan_roster.scenario("outage_cheap_trio")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 2)
        # Only erin (id/addr) and heidi (kin) remain on the roster.
        self.assertEqual(
            r.assignments,
            {f"{PROOF_ID}#1": "erin", f"{PROOF_KIN}#1": "heidi"},
        )
        self.assertEqual(
            r.unavailable_guardian_ids, ("bob", "dave", "frank")
        )
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_outage_set_with_non_guardian_member(self):
        r = self.plan_roster.scenario("outage_with_non_guardian")
        self.assertEqual(
            r.assignments, self.plan_roster.scenario("outage_bob").assignments
        )
        self.assertEqual(r.ignored_member_ids, ("member_x",))
        self.assertEqual(r.unavailable_guardian_ids, ("bob",))
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_empty_outage_set_is_feasible_and_reproduces_roster(self):
        r = self.plan_roster.scenario("outage_none")
        self.assertTrue(r.feasible)
        self.assertEqual(r.max_fillable, 5)
        self.assertEqual(r.assignments, self.plan_roster.roster.assignments)
        self.assertEqual(r.unavailable_guardian_ids, ())
        self.assertEqual(r.ignored_member_ids, ())
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_pool_all_rescues_outage_bob_with_unrostered_guardians(self):
        r = self.plan_all.scenario("outage_bob")
        self.assertTrue(r.feasible)
        self.assertEqual(r.max_fillable, 5)
        self.assertEqual(
            r.assignments,
            {
                f"{PROOF_ID}#1": "alice",
                f"{PROOF_ID}#2": "erin",
                f"{PROOF_KIN}#1": "carol",
                f"{PROOF_KIN}#2": "grace",
                f"{PROOF_ADDR}#1": "frank",
            },
        )
        # No conflict pair is double-assigned: bob is out, dave/heidi unused.
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_pool_all_still_blocked_by_crossing_conflicts(self):
        r = self.plan_all.scenario("outage_carol_dave")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 4)
        self.assertEqual(validate_arrangement(self.request, r), [])
        # The max arrangement must respect every conflict edge.
        assigned = set(r.assignments.values())
        for a, b in self.request.conflicts:
            self.assertFalse(a in assigned and b in assigned)

    def test_pool_all_erin_heidi_max_four(self):
        r = self.plan_all.scenario("outage_erin_heidi")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 4)
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_pool_all_cheap_trio_can_still_fill_four(self):
        r = self.plan_all.scenario("outage_cheap_trio")
        self.assertFalse(r.feasible)
        self.assertEqual(r.max_fillable, 4)
        self.assertEqual(validate_arrangement(self.request, r), [])

    def test_all_scenarios_valid_in_both_pools(self):
        for plan in (self.plan_roster, self.plan_all):
            for scenario in plan.scenarios:
                self.assertEqual(
                    validate_arrangement(self.request, scenario), [],
                    msg=scenario.scenario_id,
                )

    def test_plan_serializes_to_json(self):
        payload = self.plan_roster.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("outage_cheap_trio", text)
        again = json.loads(text)
        self.assertEqual(
            again["roster"]["total_maintenance_cost"], 27
        )


class ApiSurfaceTests(unittest.TestCase):
    def test_solve_outage_scenario_convenience(self):
        request = build_drill_request()
        result = solve_outage_scenario(request, "outage_cheap_trio", pool="roster")
        self.assertEqual(result.max_fillable, 2)
        result_all = solve_outage_scenario(request, "outage_cheap_trio", pool="all")
        self.assertEqual(result_all.max_fillable, 4)

    def test_unknown_scenario_id_raises_keyerror(self):
        with self.assertRaises(KeyError):
            solve_outage_scenario(build_simple_request(), "does-not-exist")

    def test_unknown_pool_raises_input_error(self):
        planner = DrillPlanner(build_simple_request())
        with self.assertRaises(DrillInputError):
            planner.plan(pool="magic")

    def test_explicit_candidate_ids(self):
        request = build_drill_request()
        planner = DrillPlanner(request)
        scenario = OutageScenario("only_bob", set())  # nobody unavailable
        result = planner.solve_scenario(scenario, candidate_ids=["bob"])
        self.assertEqual(result.pool_guardian_ids, ("bob",))
        self.assertEqual(result.max_fillable, 1)
        self.assertEqual(result.assignments, {f"{PROOF_ID}#1": "bob"})
        self.assertEqual(validate_arrangement(request, result), [])

    def test_explicit_unknown_candidate_raises(self):
        planner = DrillPlanner(build_simple_request())
        with self.assertRaises(DrillInputError):
            planner.solve_scenario(
                OutageScenario("s", set()), candidate_ids=["ghost"]
            )


class InfeasibleBaselineTests(unittest.TestCase):
    def test_roster_infeasible_carries_max_fill_diagnostic(self):
        # Two id positions but only one guardian can present id.
        request = DrillRequest(
            guardians=[Guardian("only", {PROOF_ID}, maintenance_cost=1)],
            requirements=[ProofRequirement(PROOF_ID, 2)],
            outages=[OutageScenario("s", set())],
        )
        with self.assertRaises(RosterInfeasibleError) as ctx:
            select_min_cost_roster(request)
        err = ctx.exception
        self.assertEqual(err.total_positions, 2)
        self.assertEqual(err.max_fillable, 1)
        self.assertEqual(err.max_arrangement, {f"{PROOF_ID}#1": "only"})
        with self.assertRaises(RosterInfeasibleError):
            plan_drill(request)

    def test_conflict_can_make_baseline_infeasible(self):
        # Two identical slots, two guardians that conflict pairwise.
        request = DrillRequest(
            guardians=[
                Guardian("a", {PROOF_ID}, maintenance_cost=1),
                Guardian("b", {PROOF_ID}, maintenance_cost=1),
            ],
            requirements=[ProofRequirement(PROOF_ID, 2)],
            conflicts=[("a", "b")],
        )
        with self.assertRaises(RosterInfeasibleError) as ctx:
            plan_drill(request)
        self.assertEqual(ctx.exception.max_fillable, 1)


class VacuousPlanTests(unittest.TestCase):
    def test_no_guardians_no_positions(self):
        request = DrillRequest(
            guardians=[],
            requirements=[],
            outages=[OutageScenario("empty", frozenset())],
            name="空演练",
        )
        plan = plan_drill(request)
        self.assertEqual(plan.roster.roster_ids, ())
        self.assertEqual(plan.roster.total_maintenance_cost, 0)
        self.assertEqual(len(plan.scenarios), 1)
        s = plan.scenarios[0]
        self.assertTrue(s.feasible)
        self.assertEqual((s.max_fillable, s.total_positions), (0, 0))
        self.assertEqual(s.assignments, {})
        self.assertEqual(validate_arrangement(request, plan.roster), [])
        self.assertEqual(validate_arrangement(request, s), [])


if __name__ == "__main__":
    unittest.main()
