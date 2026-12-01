"""The required worked-example check:

* every scenario individually has a cheaper full-foresight (clairvoyant) plan;
* the clairvoyant prefixes conflict on a segment where the scenarios still
  share one information node (so the site cannot pick a side in advance);
* blindly executing one side's foresight sequence is infeasible in the other
  world or has a worse worst bill than the minimax policy.

The instance and all numbers are produced by
:func:`demand_scheduler.showcase.build_showcase_problem` and solved by the
exact DP; assertions use exact ``Fraction`` gaps (not floating tolerance).
"""

import unittest
from fractions import Fraction

from demand_scheduler import build_showcase_problem, solve
from demand_scheduler.showcase import compute_showcase_check


class TestShowcaseCannotPickSide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.problem = build_showcase_problem()
        cls.sol = solve(cls.problem, clairvoyant=True)
        cls.check = compute_showcase_check(cls.sol)

    def test_instance_shape(self):
        p = self.problem
        self.assertEqual(p.T, 7)
        self.assertEqual(len(p.scenarios), 2)
        self.assertEqual([s.scenario_id for s in p.scenarios],
                         ["world_a", "world_b"])
        # Both notices are published only at boundary 1 -> segment 0 is the
        # single blind common-prefix decision.
        for sc in p.scenarios:
            self.assertEqual(sc.notices[0].arrive_at, 1)
        tree = self.sol.tree
        self.assertEqual(len(tree.roots), 1)
        self.assertEqual(tree.node_at[0][0], tree.node_at[0][1])

    def test_robust_policy_is_feasible_and_matches_dp(self):
        self.assertTrue(self.check["all_scenarios_have_cheaper_clairvoyant"] is True)
        for sid, res in self.sol.scenario_results.items():
            self.assertTrue(res.feasible, msg=(sid, res.violations))
            self.assertEqual(len(res.traces), 7)
        self.assertEqual(self.sol.dp_worst_bill, self.sol.worst_bill)
        self.assertEqual(self.sol.worst_scenario_id, "world_b")
        self.assertEqual(self.sol.worst_bill, Fraction(38107, 270))

    def test_every_scenario_has_strictly_cheaper_clairvoyant_plan(self):
        for sid, c in self.sol.clairvoyant.items():
            robust_bill = self.sol.scenario_results[sid].total_bill
            gap = robust_bill - c.bill
            self.assertGreater(gap, Fraction(1),
                               msg=f"{sid} gap too small: {gap}")
            # Recorded exact gaps from the measured run (regression guard).
        gaps = {sid: self.sol.scenario_results[sid].total_bill - c.bill
                for sid, c in self.sol.clairvoyant.items()}
        self.assertEqual(gaps["world_a"], Fraction(7741, 2700))
        self.assertEqual(gaps["world_b"], Fraction(2429, 900))

    def test_clairvoyant_prefixes_conflict_on_shared_segment_zero(self):
        conflicts = self.check["common_prefix_conflict_segments"]
        self.assertTrue(conflicts, "expected at least one shared-prefix conflict")
        t0 = [c for c in conflicts if c["t"] == 0]
        self.assertEqual(len(t0), 1)
        c0 = t0[0]
        self.assertEqual(c0["clairvoyant_actions"],
                         {"world_a": 2, "world_b": 4})
        # The exact minimax compromise is the interior discrete action +3.
        self.assertEqual(c0["robust_shared_action"], 3)
        self.assertEqual(self.sol.policy_action[0], 3)
        # The two unilateral optimum prefixes are different integers: no single
        # common action can realise both foresight plans.
        self.assertNotEqual(
            self.sol.clairvoyant["world_a"].actions[0],
            self.sol.clairvoyant["world_b"].actions[0],
        )

    def test_naive_side_picking_fails_in_the_other_world(self):
        naive = self.check["naive_side_picking"]
        # Following world_a's foresight sequence open-loop violates world_b's
        # tight t5/t6 cap; following world_b's violates world_a's t2..t4 cap.
        self.assertFalse(naive["world_a"]["all_feasible"])
        self.assertGreaterEqual(naive["world_a"]["violation_count"], 2)
        self.assertFalse(naive["world_b"]["all_feasible"])
        self.assertGreaterEqual(naive["world_b"]["violation_count"], 3)
        # Even when an open-loop guess happens to stay feasible somewhere, the
        # minimax policy is no worse (open-loop is a restricted tree policy).
        self.assertTrue(self.check["robust_beats_every_naive_pick"])

    def test_printed_evidence_contains_gap_table(self):
        report = self.sol.render_report()
        self.assertIn("预知计划对照", report)
        self.assertIn("136.1563", report)
        self.assertIn("141.1370", report)
        self.assertIn("u=+3", self.sol.action_tree_text())


if __name__ == "__main__":
    unittest.main()
