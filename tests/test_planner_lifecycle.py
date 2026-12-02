import unittest

from regression_orchestrator import (
    PlanningError,
    plan_regression,
    replay_plan,
)
from regression_orchestrator.fixtures import lifecycle_payload, simple_choice_payload
from regression_orchestrator.model import check_requirements, normalize_payload


class LifecyclePlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = lifecycle_payload()
        cls.plan = plan_regression(cls.payload)

    def test_plan_is_feasible_optimal_and_covers_all_controls(self):
        plan = self.plan
        self.assertTrue(plan["feasible"])
        self.assertTrue(plan["optimal"])
        self.assertEqual(plan["total_duration"], 30)
        self.assertEqual(plan["case_count"], 10)
        self.assertEqual(
            plan["control_points"],
            ["audit", "file_access", "subprocess_isolation"],
        )
        self.assertEqual(
            {case_id for case_id in plan["case_order"]},
            {
                "file-upgrade",
                "isolation-upgrade",
                "audit-upgrade",
                "file-reconnect",
                "isolation-reconnect",
                "audit-reconnect",
                "file-rollback",
                "isolation-rollback",
                "audit-rollback",
                "chain-audit-lineage",
            },
        )
        self.assertEqual(
            plan["preparation_order"],
            ["upgrade_agent", "reconnect_agent", "rollback_agent"],
        )
        self.assertEqual(
            {control: len(entries) for control, entries in plan["coverage"].items()},
            {
                "file_access": 3,
                "subprocess_isolation": 3,
                "audit": 4,
            },
        )

    def test_every_planned_case_has_passing_step_evidence(self):
        for evidence in self.plan["evidence"]:
            self.assertTrue(evidence["executed"], evidence["case_id"])
            self.assertTrue(evidence["passed"], evidence["case_id"])
            self.assertTrue(evidence["steps"])
            for step in evidence["steps"]:
                self.assertTrue(step["verdict_match"], step)
                self.assertTrue(step["audit_match"], step)

        self.assertEqual(
            self.plan["replay_summary"]["audit_event_count"],
            19,
        )
        self.assertTrue(self.plan["replay_summary"]["feasible"])
        self.assertEqual(
            self.plan["replay_summary"]["final_state"]["stage"],
            "rollback",
        )
        self.assertEqual(
            self.plan["replay_summary"]["final_state"]["active_session_id"],
            "s-rollback",
        )

    def test_each_case_runs_under_its_declared_precondition(self):
        normalized = normalize_payload(self.payload)
        cases = {case["id"]: case for case in normalized["cases"]}
        for step in self.plan["sequence"]:
            if step["kind"] != "case":
                continue
            case = cases[step["id"]]
            unmet = check_requirements(step["state_before"], case["requires"])
            self.assertEqual(
                unmet,
                [],
                f"{step['id']} ran without declared preconditions: {unmet}",
            )

    def test_timeline_evidence_is_monotonic_and_costs_sum(self):
        previous_end = 0
        for step in self.plan["sequence"]:
            self.assertEqual(step["time_start"], previous_end)
            self.assertEqual(step["time_end"], previous_end + step["duration"])
            previous_end = step["time_end"]
        self.assertEqual(previous_end, self.plan["total_duration"])

    def test_replay_plan_matches_planner_summary(self):
        replay = replay_plan(self.payload, self.plan)
        self.assertTrue(replay["feasible"])
        self.assertEqual(replay["total_duration"], self.plan["total_duration"])
        self.assertEqual(
            replay["covered_case_ids"],
            sorted(self.plan["case_order"]),
        )
        self.assertEqual(replay["final_state"], self.plan["replay_summary"]["final_state"])

    def test_search_reports_exact_dijkstra_statistics(self):
        stats = self.plan["search_stats"]
        self.assertGreater(stats["expanded_nodes"], 0)
        self.assertGreater(stats["generated_edges"], 0)
        self.assertEqual(stats["goal_node"]["mask"], (1 << 10) - 1)


class OptimalityAndFailureTests(unittest.TestCase):
    def test_planner_chooses_cheaper_setup(self):
        plan = plan_regression(simple_choice_payload())
        self.assertEqual(plan["total_duration"], 3)
        self.assertEqual(
            [step["id"] for step in plan["sequence"]],
            ["fast_setup", "file-check"],
        )

    def test_time_horizon_is_enforced(self):
        payload = simple_choice_payload()
        self.assertEqual(plan_regression(payload, time_horizon=3)["total_duration"], 3)
        with self.assertRaises(PlanningError):
            plan_regression(payload, time_horizon=2)

        payload["time_horizon"] = 3
        self.assertEqual(plan_regression(payload)["total_duration"], 3)
        payload["time_horizon"] = 2
        with self.assertRaises(PlanningError):
            plan_regression(payload)

    def test_twenty_integer_time_step_horizon_fits_residual_sample(self):
        from regression_orchestrator.fixtures import residual_trap_payload

        payload = residual_trap_payload()
        plan = plan_regression(payload, time_horizon=20)
        self.assertEqual(plan["total_duration"], 6)
        self.assertLessEqual(plan["total_duration"], 20)

        lifecycle = lifecycle_payload()
        with self.assertRaises(PlanningError):
            plan_regression(lifecycle, time_horizon=20)

    def test_impossible_precondition_raises_diagnostic_error(self):
        payload = {
            "policy_versions": [
                {"id": "p", "stage": "baseline", "default_verdict": "allow", "rules": {}}
            ],
            "initial_state": {
                "policy_id": "p",
                "stage": "baseline",
                "active_session_id": None,
                "sessions": {},
                "flags": [],
            },
            "preparation_actions": [],
            "cases": [
                {
                    "id": "missing-stage-case",
                    "control_point": "file_access",
                    "requires": {"stage": "future"},
                    "trajectory": [
                        {
                            "operation": "read",
                            "control_point": "file_access",
                            "duration": 1,
                            "expected_verdict": "allow",
                        }
                    ],
                }
            ],
        }
        with self.assertRaises(PlanningError) as context:
            plan_regression(payload)
        self.assertIn("no feasible ordered plan", str(context.exception))


if __name__ == "__main__":
    unittest.main()
