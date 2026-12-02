import unittest

from regression_orchestrator import execute_sequence, naive_case_serial, plan_regression, replay_plan
from regression_orchestrator.fixtures import residual_trap_payload


class ResidualSessionSerialGapTests(unittest.TestCase):
    def setUp(self):
        self.payload = residual_trap_payload()
        # A plausible manifest-order serial run: first isolation check, then the
        # reconnect action, then the audit trajectory that rebinds the active
        # session to the retained upgraded session, then the required recheck.
        self.naive_sequence = [
            {"kind": "case", "id": "iso-upgrade"},
            {"kind": "action", "id": "reconnect_agent"},
            {"kind": "case", "id": "audit-reconnect"},
            {"kind": "case", "id": "iso-reconnect"},
        ]

    def test_direct_serial_order_misses_residual_isolation_recheck(self):
        report = execute_sequence(self.payload, self.naive_sequence)

        self.assertFalse(report["feasible"])
        self.assertEqual(report["missing_case_ids"], ["iso-reconnect"])
        self.assertEqual([item["id"] for item in report["blocked"]], ["iso-reconnect"])

        audit_step = report["steps"][2]
        self.assertEqual(audit_step["id"], "audit-reconnect")
        self.assertEqual(audit_step["status"], "passed")
        # The audit case's declared terminal effect leaves the old upgraded
        # session active, even though it is now marked residual.
        self.assertEqual(
            audit_step["state_after"]["active_session_id"],
            "s-upgrade",
        )
        self.assertTrue(audit_step["state_after"]["sessions"]["s-upgrade"]["residual"])

        critical_step = report["steps"][3]
        self.assertEqual(critical_step["id"], "iso-reconnect")
        self.assertEqual(critical_step["status"], "blocked")
        self.assertEqual(critical_step["duration"], 0)
        reason_text = " | ".join(critical_step["reasons"])
        self.assertIn("active_session is 's-upgrade', required 's-reconnect'", reason_text)

    def test_default_naive_case_order_without_preparation_also_does_not_cover_reconnect(self):
        report = naive_case_serial(self.payload)
        self.assertFalse(report["feasible"])
        self.assertIn("audit-reconnect", report["missing_case_ids"])
        self.assertIn("iso-reconnect", report["missing_case_ids"])
        self.assertIn("iso-upgrade", report["covered_case_ids"])

    def test_planner_reorders_before_residue_switch_and_covers_all(self):
        plan = plan_regression(self.payload)
        self.assertTrue(plan["feasible"])
        self.assertTrue(plan["optimal"])
        self.assertEqual(plan["total_duration"], 6)
        self.assertEqual(
            plan["case_order"],
            ["iso-upgrade", "iso-reconnect", "audit-reconnect"],
        )
        self.assertEqual(plan["preparation_order"], ["reconnect_agent"])

        ordered_ids = [step["id"] for step in plan["sequence"]]
        self.assertLess(
            ordered_ids.index("iso-reconnect"),
            ordered_ids.index("audit-reconnect"),
        )

        critical = next(
            step for step in plan["sequence"] if step["id"] == "iso-reconnect"
        )
        self.assertEqual(critical["state_before"]["active_session_id"], "s-reconnect")
        self.assertEqual(
            critical["state_before"]["residual_session_count"]
            if "residual_session_count" in critical["state_before"]
            else sum(
                1
                for session in critical["state_before"]["sessions"].values()
                if session.get("residual")
            ),
            2,
        )
        self.assertTrue(critical["evidence"]["passed"])
        self.assertEqual(
            [step["actual_verdict"] for step in critical["evidence"]["steps"]],
            ["deny"],
        )

        replay = replay_plan(self.payload, plan)
        self.assertTrue(replay["feasible"])
        self.assertEqual(replay["covered_case_ids"], ["audit-reconnect", "iso-reconnect", "iso-upgrade"])

    def test_planner_can_instead_insert_session_reselection_if_order_is_fixed(self):
        # The planner is not limited to permuting cases: if the audit case must
        # precede the isolation recheck, the approved reselection action makes
        # the required active session available at cost one.
        forced_sequence = [
            {"kind": "case", "id": "iso-upgrade"},
            {"kind": "action", "id": "reconnect_agent"},
            {"kind": "case", "id": "audit-reconnect"},
            {"kind": "action", "id": "select_reconnect_session"},
            {"kind": "case", "id": "iso-reconnect"},
        ]
        report = execute_sequence(self.payload, forced_sequence)
        self.assertTrue(report["feasible"], report["blocked"])
        self.assertEqual(report["total_duration"], 7)
        self.assertEqual(report["missing_case_ids"], [])


if __name__ == "__main__":
    unittest.main()
