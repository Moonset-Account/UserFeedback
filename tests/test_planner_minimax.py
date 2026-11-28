import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dr_diag.examples import (
    build_cheapest_trap,
    build_interleaved_services,
    build_locked_ambiguity,
)
from dr_diag.model import Check, Result, make_problem
from dr_diag.planner import plan
from dr_diag.replay import list_branches

try:  # 包路径调用：python3 -m unittest tests.test_planner_minimax
    from .brute_force import brute_force_worst_cost, singleton_opener_cost
except ImportError:  # 发现式调用：python3 -m unittest discover -s tests
    from brute_force import brute_force_worst_cost, singleton_opener_cost


class CheapestTrapTest(unittest.TestCase):
    def setUp(self):
        self.problem = build_cheapest_trap()
        self.root = plan(self.problem)

    def test_cheapest_single_check_is_not_chosen_first(self):
        # 最便宜的 quick_log（耗时 1）反增最坏耗时；最优开局是 deep_svc。
        self.assertEqual(self.root.status, "decision")
        self.assertEqual(self.root.step.batch, ("deep_svc",))
        self.assertAlmostEqual(self.root.step.duration, 4)
        self.assertFalse(self.root.step.is_parallel)

    def test_worst_cost_is_smaller_than_cheapest_first_policy(self):
        self.assertAlmostEqual(self.root.worst_remaining_cost, 4)
        # 先做 quick_log 的策略：bad -> dep_down 结束；ok 后仍须 deep_svc(4)。
        # 最坏路径 = 1 + 4 = 5，严格大于最优值 4。
        self.assertGreater(5, self.root.worst_remaining_cost)

    def test_unknown_is_a_separate_branch_not_normal(self):
        # dep_down 在 deep_svc 上是 unknown，必须独立成支并被唯一识别。
        unknown_branches = [
            (key, child)
            for key, child in self.root.children.items()
            if key[0].result is Result.UNKNOWN
        ]
        self.assertEqual(len(unknown_branches), 1)
        key, child = unknown_branches[0]
        self.assertEqual(key[0].check_id, "deep_svc")
        self.assertEqual(child.status, "identified")
        self.assertEqual(child.candidates, ("dep_down",))

    def test_indistinguishable_pair_marked_ambiguous(self):
        bad_key = next(
            key for key in self.root.children if key[0].result is Result.BAD
        )
        bad_node = self.root.children[bad_key]
        self.assertEqual(bad_node.status, "ambiguous")
        self.assertEqual(
            set(bad_node.ambiguous_candidates), {"net_flap", "disk_slow"}
        )
        self.assertAlmostEqual(bad_node.worst_remaining_cost, 0)

    def test_brute_force_agrees(self):
        self.assertAlmostEqual(
            self.root.worst_remaining_cost, brute_force_worst_cost(self.problem)
        )


class InterleavedServicesTest(unittest.TestCase):
    def setUp(self):
        self.problem = build_interleaved_services()
        self.root = plan(self.problem)

    def test_parallel_batch_is_optimal_at_root(self):
        self.assertEqual(self.root.step.batch, ("net_probe", "port_scan"))
        self.assertTrue(self.root.step.is_parallel)
        # 并行按批内最大耗时计费：max(4, 3) = 4，而非 4 + 3。
        self.assertAlmostEqual(self.root.step.duration, 4)
        # 最坏分支在 (ok, ok) 分区后还要做昂贵的 cache_ping(6)。
        self.assertAlmostEqual(self.root.worst_remaining_cost, 10)

    def test_brute_force_agrees(self):
        self.assertAlmostEqual(
            self.root.worst_remaining_cost, brute_force_worst_cost(self.problem)
        )

    def test_single_check_openers_are_strictly_worse(self):
        # 用独立暴力参考实现计算“先单独做某条检查”的固定策略最坏耗时，
        # 每个单检开局都严格差于并行根批次的最优值。
        for cid in ("cache_ping", "net_probe", "port_scan"):
            cost = singleton_opener_cost(self.problem, cid)
            self.assertGreater(
                cost,
                self.root.worst_remaining_cost,
                msg=f"单检开局 {cid!r} 不应优于并行根批次",
            )

    def test_locked_check_only_appears_after_unlocking_check(self):
        # deep_trace 要求 net_probe 先完成：每条含 deep_trace 的路径上，
        # net_probe 必须出现在更早的批次。
        for branch in list_branches(self.root):
            seen = [obs.check_id for obs in branch.observations]
            if "deep_trace" in seen:
                self.assertIn("net_probe", seen)
                self.assertLess(seen.index("net_probe"), seen.index("deep_trace"))

    def test_every_branch_cost_within_root_worst_cost(self):
        for branch in list_branches(self.root):
            self.assertLessEqual(
                branch.cumulative_cost, self.root.worst_remaining_cost
            )

    def test_partition_counts_and_unknown_observations(self):
        # 根批次产生 4 个结果向量分区。
        self.assertEqual(len(self.root.children), 4)
        # unknown 不一定出现在根批次，但整棵树的观测必须覆盖三值，
        # 且 unknown 始终作为独立结果出现，绝不并入 ok 分区。
        all_results = set()

        def collect(node):
            if node.is_leaf:
                return
            for key in node.children:
                for obs in key:
                    all_results.add(obs.result)
                collect(node.children[key])

        collect(self.root)
        self.assertEqual(all_results, set(Result))

    def test_tree_contains_ambiguous_leaf_with_unseparable_group(self):
        ambiguous = [b for b in list_branches(self.root) if b.status == "ambiguous"]
        self.assertEqual(len(ambiguous), 1)
        self.assertEqual(
            set(ambiguous[0].terminal.ambiguous_candidates),
            {"healthy", "quiet_twin", "quiet_twin2"},
        )

    def test_incompatible_checks_never_share_a_batch(self):
        # cache_ping 与任何检查都未声明并行关系，任何批次都不得包含它和别的检查。
        batches = []

        def collect(node):
            if not node.is_leaf:
                batches.append(node.step.batch)
                for child in node.children.values():
                    collect(child)

        collect(self.root)
        for batch in batches:
            if "cache_ping" in batch:
                self.assertEqual(len(batch), 1)
            if "deep_trace" in batch:
                self.assertEqual(len(batch), 1)


class LockedAmbiguityTest(unittest.TestCase):
    def setUp(self):
        self.problem = build_locked_ambiguity()
        self.root = plan(self.problem)

    def test_unlock_then_ambiguous_leaf(self):
        self.assertEqual(self.root.step.batch, ("net_probe",))
        bad_node = self.root.children[
            next(k for k in self.root.children if k[0].result is Result.BAD)
        ]
        # net_probe=bad 后 deep_trace 解锁，三个坏组合在该检查上再分区。
        self.assertEqual(bad_node.step.batch, ("deep_trace",))
        unknown_leaf = bad_node.children[
            next(k for k in bad_node.children if k[0].result is Result.UNKNOWN)
        ]
        self.assertEqual(unknown_leaf.status, "ambiguous")
        self.assertEqual(
            set(unknown_leaf.ambiguous_candidates),
            {"net_bad", "net_bad_twin"},
        )
        bad_leaf = bad_node.children[
            next(k for k in bad_node.children if k[0].result is Result.BAD)
        ]
        self.assertEqual(bad_leaf.candidates, ("cfg_bad",))

    def test_brute_force_agrees(self):
        self.assertAlmostEqual(
            self.root.worst_remaining_cost, brute_force_worst_cost(self.problem)
        )
        self.assertAlmostEqual(self.root.worst_remaining_cost, 9)


class EdgeCaseTest(unittest.TestCase):
    def test_single_scenario_is_identified_without_checks(self):
        problem = make_problem(
            scenarios=["only_one"],
            checks=[Check("c1", duration=3)],
            results={"only_one": {"c1": Result.OK}},
        )
        root = plan(problem)
        self.assertEqual(root.status, "identified")
        self.assertEqual(root.candidates, ("only_one",))
        self.assertAlmostEqual(root.worst_remaining_cost, 0)

    def test_no_discriminating_check_is_ambiguous(self):
        problem = make_problem(
            scenarios=["s1", "s2"],
            checks=[Check("c1", duration=2)],
            results={
                "s1": {"c1": Result.OK},
                "s2": {"c1": Result.OK},
            },
        )
        root = plan(problem)
        self.assertEqual(root.status, "ambiguous")
        self.assertEqual(set(root.ambiguous_candidates), {"s1", "s2"})

    def test_unknown_does_not_match_ok_when_partitioning(self):
        # 两个组合仅以 ok/unknown 区分，必须可被区分（未知不等于正常）。
        problem = make_problem(
            scenarios=["s1", "s2"],
            checks=[Check("c1", duration=2)],
            results={
                "s1": {"c1": Result.OK},
                "s2": {"c1": Result.UNKNOWN},
            },
        )
        root = plan(problem)
        self.assertEqual(len(root.children), 2)
        for child in root.children.values():
            self.assertEqual(child.status, "identified")

    def test_zero_duration_allowed(self):
        problem = make_problem(
            scenarios=["s1", "s2"],
            checks=[Check("c1", duration=0)],
            results={
                "s1": {"c1": Result.OK},
                "s2": {"c1": Result.BAD},
            },
        )
        root = plan(problem)
        self.assertAlmostEqual(root.worst_remaining_cost, 0)

    def test_three_way_split_and_brute_force(self):
        problem = make_problem(
            scenarios=["s1", "s2", "s3"],
            checks=[
                Check("a", duration=3, parallel_with=frozenset({"b"})),
                Check("b", duration=5, parallel_with=frozenset({"a"})),
            ],
            results={
                "s1": {"a": Result.OK, "b": Result.OK},
                "s2": {"a": Result.BAD, "b": Result.UNKNOWN},
                "s3": {"a": Result.BAD, "b": Result.BAD},
            },
        )
        root = plan(problem)
        self.assertAlmostEqual(
            root.worst_remaining_cost, brute_force_worst_cost(problem)
        )
        # 并行批次 max(3,5)=5 与单做 b(5) 打平，字典序下 ("a","b")
        # 长度更长不参与单检查比较；打平取批次元组字典序最小者。
        self.assertIn(root.step.batch, (("a", "b"), ("b",)))
        self.assertAlmostEqual(root.worst_remaining_cost, 5)


if __name__ == "__main__":
    unittest.main()
