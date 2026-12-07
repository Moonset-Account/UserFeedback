"""内置合成演示场景的回归测试（同时作为 README 验证范围的可执行证据）。"""

import unittest

from signoff.demo import demo_summary


class DemoScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.summary = demo_summary()

    def test_demo_replay_is_consistent(self) -> None:
        self.assertTrue(self.summary["replay_digest_match"])
        self.assertTrue(self.summary["fragments_replay_ok"])
        self.assertGreater(self.summary["fragment_count"], 0)
        self.assertGreater(self.summary["operation_count"], 0)

    def test_demo_clause_outcomes(self) -> None:
        by_id = {c["clause_id"]: c for c in self.summary["clauses"]}
        self.assertTrue(by_id["cA"]["satisfied"])
        self.assertEqual(by_id["cA"]["reason"], "inherited_completed_clause")
        self.assertTrue(by_id["cB"]["satisfied"])
        self.assertEqual(by_id["cB"]["reason"], "inherited_completed_clause")
        self.assertFalse(by_id["cC"]["satisfied"])
        self.assertEqual(by_id["cC"]["reason"], "broken_continuity")
        self.assertFalse(by_id["cD"]["satisfied"])
        self.assertEqual(by_id["cD"]["reason"], "voided_by_revision")
        self.assertFalse(self.summary["all_satisfied"])

    def test_demo_credentials_carry_lineage(self) -> None:
        creds = {c["clause_id"]: c for c in self.summary["credentials"]}
        self.assertEqual(set(creds), {"cA", "cB"})
        self.assertEqual(creds["cA"]["provenance"], "inherited")
        self.assertTrue(creds["cA"]["inherited_from"].startswith("cred-"))
        self.assertEqual(creds["cA"]["dwell_seconds"], 7.0)
        self.assertEqual(creds["cB"]["device_id"], "kiosk-demo")
        self.assertEqual(creds["cB"]["dwell_seconds"], 4.0)

    def test_demo_missing_reasons(self) -> None:
        by_id = {m["clause_id"]: m for m in self.summary["missing"]}
        self.assertEqual(by_id["cC"]["reason"], "broken_continuity")
        self.assertEqual(by_id["cC"]["best_single_session_dwell"], 2.5)
        self.assertEqual(by_id["cD"]["reason"], "voided_by_revision")
        self.assertTrue(by_id["cD"]["revision_voided"])


if __name__ == "__main__":
    unittest.main()
