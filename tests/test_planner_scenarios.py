"""两个手工场景的规划结果、最优代价、共享计数与合成明文复算测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ringplanner import (  # noqa: E402
    GROUP_PLAINTEXT,
    SHARING_PLAINTEXT,
    group_sum_spec,
    plan,
    replay_plan,
    sharing_spec,
    synthetic_plaintext,
)
from ringplanner.symbolic import check_symbolic_contract, run_symbolic  # noqa: E402


class TestGroupSumNormalScenario(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = group_sum_spec()
        cls.result = plan(cls.spec)

    def test_spec_has_eleven_candidates_within_limit(self):
        self.assertEqual(len(self.spec.productions), 11)

    def test_planner_succeeds_and_is_unique_chain(self):
        self.assertTrue(self.result.ok, self.result.reason)
        self.assertIsNotNone(self.result.best)
        # 所有 11 条产生式都在同一条依赖链上且无替代，故恰有一个合法配置。
        self.assertEqual(self.result.configs_feasible, 1)
        self.assertEqual(self.result.configs_evaluated, 2 ** 11)

    def test_minimum_rotation_count_is_four(self):
        self.assertEqual(self.result.best.cost_rotations, 4)
        rot_pids = [p.pid for p in self.result.best.steps if p.kind == "rotate"]
        self.assertEqual(
            set(rot_pids),
            {"rot_a0_p4", "rot_a1_p3", "rot_b2_p3", "rot_b3_p2"},
        )

    def test_symbolic_contract_exact(self):
        p = self.result.best
        env = run_symbolic(self.spec, p.steps)
        report = check_symbolic_contract(self.spec, env)
        self.assertTrue(report.ok, report.problems)
        result_vec = env["result"]
        self.assertEqual(result_vec.forms[4], (1, 1, 0, 0, 0, 0, 0, 0))
        self.assertEqual(result_vec.forms[5], (0, 0, 1, 1, 0, 0, 0, 0))
        for s in (0, 1, 2, 3, 6, 7):
            self.assertTrue(result_vec.slot_is_zero(s), f"slot {s} 非零")

    def test_replay_with_named_synthetic_plaintext(self):
        p = self.result.best
        rep = replay_plan(p, GROUP_PLAINTEXT)
        self.assertTrue(rep.ok, rep.report.zero_violations)
        self.assertEqual(rep.env["result"][4], 30)   # 10 + 20
        self.assertEqual(rep.env["result"][5], 70)   # 30 + 40
        for s in (0, 1, 2, 3, 6, 7):
            self.assertEqual(rep.env["result"][s], 0)

    def test_replay_across_random_and_edge_plaintexts(self):
        p = self.result.best
        for kind, seed in (("random", 1), ("random", 2), ("edge", 3)):
            pt = synthetic_plaintext(8, kind=kind, seed=seed)
            rep = replay_plan(p, pt)
            self.assertTrue(rep.ok, (kind, rep.report.zero_violations,
                                     [r for r in rep.report.check_results if not r.ok]))
            self.assertEqual(rep.env["result"][4], pt[0] + pt[1])
            self.assertEqual(rep.env["result"][5], pt[2] + pt[3])

    def test_sequence_dict_is_serializable_and_ordered(self):
        p = self.result.best
        seq = p.sequence_dicts()
        self.assertEqual([s["order"] for s in seq], list(range(1, len(seq) + 1)))
        self.assertEqual(seq[0]["target"], "slot_a0")  # 拓扑最前的掩码之一
        # JSON 可序列化
        import json
        blob = json.dumps(p.to_dict(), ensure_ascii=False)
        self.assertIn("cost_rotations", blob)


class TestSharingAlternativesInterleaving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = sharing_spec()
        cls.result = plan(cls.spec)

    def test_exhaustive_config_count(self):
        # 9 个目标组：其中 ra、out_b 各 2 个实现（3 选择含不选），
        # 其余 7 组各 1 个实现（2 选择）=> 3*3*2^7 = 1152。
        self.assertEqual(self.result.configs_evaluated, 1152)
        self.assertTrue(self.result.ok, self.result.reason)

    def test_optimal_plan_uses_shared_cheap_impl(self):
        p = self.result.best
        self.assertEqual(p.cost_rotations, 2)
        self.assertEqual(
            p.ordered_ids,
            ("m_a", "m_b", "m_c", "r_ra_direct", "r_rb", "add_oa", "add_ob"),
        )
        ids = set(p.ordered_ids)
        self.assertIn("r_ra_direct", ids)
        self.assertIn("r_rb", ids)
        # 昂贵替代路线与错误实现、死分支都不应进入最优计划。
        self.assertNotIn("r_ra_via", ids)
        self.assertNotIn("r_ma_step", ids)
        self.assertNotIn("add_ob_bad", ids)
        self.assertNotIn("decoy_dead", ids)

    def test_shared_intermediate_rotation_counted_once(self):
        p = self.result.best
        # ra 被两个 add 步骤引用，但只有一个产生式产出 ra。
        ra_references = [s.pid for s in p.steps if "ra" in s.refs]
        ra_producers = [s.pid for s in p.steps if s.target == "ra"]
        self.assertEqual(set(ra_references), {"add_oa", "add_ob"})
        self.assertEqual(ra_producers, ["r_ra_direct"])
        # 代价只含两次轮换：ra 一次 + rb 一次（不是按引用计 3 次）。
        self.assertEqual(
            sum(s.rotation_count for s in p.steps), p.cost_rotations
        )
        self.assertEqual(p.cost_rotations, 2)

    def test_symbolic_and_plaintext_contract(self):
        p = self.result.best
        env = run_symbolic(self.spec, p.steps)
        report = check_symbolic_contract(self.spec, env)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(env["out_a"].forms[2], (1, 1, 0, 0))
        self.assertEqual(env["out_b"].forms[2], (1, 0, 1, 0))
        for name in ("out_a", "out_b"):
            for s in range(4):
                if s != 2:
                    self.assertTrue(env[name].slot_is_zero(s))

        rep = replay_plan(p, SHARING_PLAINTEXT)
        self.assertTrue(rep.ok, rep.report.zero_violations)
        self.assertEqual(rep.env["out_a"][2], 300)
        self.assertEqual(rep.env["out_b"][2], 400)

    def test_costlier_alternative_is_present_in_feasible_set_or_rejected(self):
        # 穷举结果中至少存在若干合法计划；任何合法计划代价都不小于最优 2。
        self.assertGreaterEqual(len(self.result.feasible), 1)
        for pl in self.result.feasible:
            self.assertGreaterEqual(pl.cost_rotations, 2)
        costs = sorted({pl.cost_rotations for pl in self.result.feasible})
        self.assertEqual(costs[0], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
