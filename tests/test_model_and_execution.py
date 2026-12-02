import unittest

from regression_orchestrator.fixtures import lifecycle_payload, simple_choice_payload
from regression_orchestrator.model import (
    InputValidationError,
    apply_effects,
    check_requirements,
    normalize_payload,
)
from regression_orchestrator.simulator import execute_case, execute_sequence


class ModelAndExecutionTests(unittest.TestCase):
    def test_lifecycle_fixture_validates_within_limits(self):
        payload = lifecycle_payload()
        data = normalize_payload(payload)
        self.assertEqual(len(data["cases"]), 10)
        self.assertEqual(
            sum(len(case["trajectory"]) for case in data["cases"]), 19
        )
        for case in data["cases"]:
            self.assertLessEqual(len(case["trajectory"]), 20)

    def test_requirements_detect_residual_session_and_active_state(self):
        state = {
            "policy_id": "p2",
            "stage": "reconnect",
            "active_session_id": "s-new",
            "chain_preserved": True,
            "sessions": {
                "s-old": {"connected": True, "isolation_enabled": False, "residual": True},
                "s-new": {"connected": True, "isolation_enabled": True, "residual": False},
            },
        }
        self.assertEqual(
            check_requirements(
                state,
                {
                    "stage": "reconnect",
                    "active_session": "s-new",
                    "isolation_session": True,
                    "residual_session_count": 1,
                    "chain_preserved": True,
                },
            ),
            [],
        )
        reasons = check_requirements(
            state,
            {"active_session": "s-old", "isolation_session": True, "residual_session_count": 2},
        )
        self.assertTrue(any("active_session is 's-new'" in reason for reason in reasons))
        self.assertTrue(any("residual_session_count is 1" in reason for reason in reasons))

        stale_active_state = dict(state, active_session_id="s-old")
        stale_reasons = check_requirements(
            stale_active_state,
            {"active_session": "s-old", "isolation_session": True, "residual_session_count": 2},
        )
        self.assertTrue(any("no enabled subprocess isolation" in reason for reason in stale_reasons))
        self.assertTrue(any("residual_session_count is 1" in reason for reason in stale_reasons))

    def test_reset_baseline_rebuilds_and_invalidates_same_upgrade_chain(self):
        payload = lifecycle_payload()
        state = normalize_payload(payload)["initial_state"]
        reset = apply_effects(
            state, {"reset_baseline": True}, payload["baseline_state"]
        )
        self.assertEqual(reset["policy_id"], "baseline-v1")
        self.assertEqual(reset["stage"], "baseline")
        self.assertFalse(reset["chain_preserved"])
        self.assertIsNone(reset["chain_id"])
        self.assertEqual(reset["baseline_generation"], 2)
        self.assertIn("baseline_rebuilt", reset["flags"])

        reasons = check_requirements(
            reset, {"chain_id": "chain-upgrade-001", "chain_preserved": True}
        )
        self.assertEqual(len(reasons), 2)

    def test_execute_case_evaluates_phase_specific_verdicts_and_audit(self):
        payload = normalize_payload(lifecycle_payload())
        state = payload["initial_state"]

        upgrade_state = apply_effects(
            state,
            payload["preparation_actions"][0]["effects"],
            payload.get("baseline_state"),
        )
        file_case = next(c for c in payload["cases"] if c["id"] == "file-upgrade")
        result = execute_case(upgrade_state, file_case, payload["policy_versions"])
        self.assertTrue(result["executed"])
        self.assertTrue(result["passed"])
        self.assertEqual(
            [step["actual_verdict"] for step in result["steps"]],
            ["deny", "deny"],
        )
        self.assertEqual(len(result["audit_log"]), 2)

        rollback_state = apply_effects(
            upgrade_state,
            payload["preparation_actions"][1]["effects"],
            payload.get("baseline_state"),
        )
        rollback_state = apply_effects(
            rollback_state,
            payload["preparation_actions"][2]["effects"],
            payload.get("baseline_state"),
        )
        rollback_file = next(c for c in payload["cases"] if c["id"] == "file-rollback")
        rollback_result = execute_case(
            rollback_state, rollback_file, payload["policy_versions"]
        )
        self.assertTrue(rollback_result["passed"])
        self.assertEqual(
            [step["actual_verdict"] for step in rollback_result["steps"]],
            ["deny", "allow"],
        )
        # The rolled-back policy still writes audit records for all abstract steps.
        self.assertEqual(len(rollback_result["audit_log"]), 2)

    def test_blocked_case_does_not_mutate_input_state(self):
        payload = normalize_payload(simple_choice_payload())
        case = payload["cases"][0]
        result = execute_case(payload["initial_state"], case, payload["policy_versions"])
        self.assertFalse(result["executed"])
        self.assertFalse(result["passed"])
        self.assertTrue(result["blocked_reasons"])
        self.assertEqual(payload["initial_state"]["stage"], "baseline")
        self.assertEqual(result["state_after"], payload["initial_state"])

    def test_execute_sequence_records_blocked_unknown_and_success(self):
        payload = simple_choice_payload()
        report = execute_sequence(
            payload,
            [
                {"kind": "case", "id": "file-check"},
                {"kind": "action", "id": "fast_setup"},
                {"kind": "case", "id": "file-check"},
                {"kind": "action", "id": "does-not-exist"},
            ],
        )
        self.assertFalse(report["feasible"])
        self.assertEqual(report["total_duration"], 3)  # blocked first costs 0; setup 2 + case 1
        statuses = [step["status"] for step in report["steps"]]
        self.assertEqual(statuses, ["blocked", "success", "passed", "error"])
        self.assertIn("file-check", report["covered_case_ids"])


class InputValidationTests(unittest.TestCase):
    def test_rejects_more_than_twelve_cases(self):
        payload = lifecycle_payload()
        base_case = payload["cases"][0]
        while len(payload["cases"]) < 13:
            clone = dict(base_case)
            clone["id"] = f"extra-{len(payload['cases'])}"
            clone["trajectory"] = [dict(base_case["trajectory"][0])]
            payload["cases"].append(clone)
        with self.assertRaises(InputValidationError):
            normalize_payload(payload)

    def test_rejects_more_than_twenty_trajectory_steps(self):
        payload = simple_choice_payload()
        payload["cases"][0]["trajectory"] = [
            {
                "operation": f"op-{index}",
                "control_point": "file_access",
                "duration": 1,
                "expected_verdict": "allow",
            }
            for index in range(21)
        ]
        with self.assertRaises(InputValidationError):
            normalize_payload(payload)

    def test_accepts_exactly_twenty_trajectory_steps(self):
        payload = simple_choice_payload()
        payload["cases"][0]["trajectory"] = [
            {
                "operation": f"op-{index}",
                "control_point": "file_access",
                "duration": 1,
                "expected_verdict": "allow",
            }
            for index in range(20)
        ]
        data = normalize_payload(payload)
        self.assertEqual(len(data["cases"][0]["trajectory"]), 20)

    def test_rejects_non_integer_duration_and_bad_verdict(self):
        payload = simple_choice_payload()
        payload["cases"][0]["trajectory"][0]["duration"] = 1.5
        with self.assertRaises(InputValidationError):
            normalize_payload(payload)

        payload = simple_choice_payload()
        payload["cases"][0]["trajectory"][0]["expected_verdict"] = "block"
        with self.assertRaises(InputValidationError):
            normalize_payload(payload)

    def test_unapproved_actions_are_not_available_to_planner(self):
        from regression_orchestrator import PlanningError, plan_regression

        payload = simple_choice_payload()
        for action in payload["preparation_actions"]:
            action["approved"] = False
        with self.assertRaises(PlanningError):
            plan_regression(payload)


if __name__ == "__main__":
    unittest.main()
