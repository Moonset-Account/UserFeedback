import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dr_diag.examples import (
    build_cheapest_trap,
    build_interleaved_services,
    build_locked_ambiguity,
)
from dr_diag.model import Result
from dr_diag.planner import plan
from dr_diag.replay import (
    ReplayError,
    list_branches,
    narrow_candidates,
    replay,
)


class BranchEnumerationTest(unittest.TestCase):
    def test_cheapest_trap_branches(self):
        root = plan(build_cheapest_trap())
        branches = list_branches(root)
        # deep_svc 的 ok / bad / unknown 三个结果各对应一条分支。
        self.assertEqual(len(branches), 3)
        statuses = sorted(b.status for b in branches)
        self.assertEqual(statuses, ["ambiguous", "identified", "identified"])

        # 每条分支的剩余候选互不相交且覆盖全部原始候选。
        covered = set()
        for branch in branches:
            self.assertTrue(branch.observations)
            covered.update(branch.remaining_candidates)
        self.assertEqual(
            covered,
            {"healthy", "net_flap", "disk_slow", "dep_down"},
        )

        # 可重放观测与累计耗时字段完整。
        for branch in branches:
            self.assertGreaterEqual(branch.cumulative_cost, 0)
            for obs in branch.observations:
                self.assertIsInstance(obs.result, Result)

    def test_interleaved_branches_end_in_leaf(self):
        root = plan(build_interleaved_services())
        branches = list_branches(root)
        self.assertGreater(len(branches), 1)
        for branch in branches:
            self.assertIn(branch.status, ("identified", "ambiguous"))

    def test_locked_ambiguity_branch_payload(self):
        root = plan(build_locked_ambiguity())
        ambiguous = [b for b in list_branches(root) if b.status == "ambiguous"]
        self.assertEqual(len(ambiguous), 1)
        payload = ambiguous[0].to_dict()
        self.assertEqual(
            set(payload["ambiguous_candidates"]),
            {"net_bad", "net_bad_twin"},
        )
        self.assertEqual(
            [obs["check_id"] for obs in payload["observations"]],
            ["net_probe", "deep_trace"],
        )
        self.assertEqual(payload["cumulative_cost"], 9)


class NarrowCandidatesTest(unittest.TestCase):
    def setUp(self):
        self.problem = build_cheapest_trap()

    def test_unknown_does_not_match_ok(self):
        # dep_down 的 deep_svc=unknown；按 unknown 过滤只应留下它。
        survivors = narrow_candidates(self.problem, {"deep_svc": "unknown"})
        self.assertEqual(survivors, ("dep_down",))

    def test_ok_filtering(self):
        survivors = narrow_candidates(self.problem, {"deep_svc": "ok"})
        self.assertEqual(survivors, ("healthy",))

    def test_combined_observations(self):
        survivors = narrow_candidates(
            self.problem, {"quick_log": "ok", "deep_svc": "bad"}
        )
        self.assertEqual(set(survivors), {"net_flap", "disk_slow"})

    def test_initial_pool_limits_scope(self):
        survivors = narrow_candidates(
            self.problem,
            {"quick_log": "ok"},
            initial=("net_flap", "disk_slow"),
        )
        self.assertEqual(set(survivors), {"net_flap", "disk_slow"})

    def test_unknown_check_id_rejected(self):
        with self.assertRaises(ReplayError):
            narrow_candidates(self.problem, {"ghost": "ok"})


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.root = plan(build_interleaved_services())

    def test_replay_every_branch_lands_on_matching_leaf(self):
        for branch in list_branches(self.root):
            observations = {
                obs.check_id: obs.result for obs in branch.observations
            }
            leaf = replay(self.root, observations)
            self.assertTrue(leaf.is_leaf)
            self.assertEqual(leaf.candidates, branch.remaining_candidates)

    def test_partial_replay_stops_at_internal_node(self):
        # 只给根批次（并行两条）的观测，部分重放停在子内部节点：
        # (bad, ok) 分区含 net_bad 与 net_bad_twin，需 deep_trace 再分。
        node = replay(
            self.root,
            {"net_probe": "bad", "port_scan": "ok"},
            allow_partial=True,
        )
        self.assertFalse(node.is_leaf)
        self.assertEqual(set(node.candidates), {"net_bad", "net_bad_twin"})
        self.assertEqual(node.step.batch, ("deep_trace",))

    def test_replay_missing_observation_raises(self):
        with self.assertRaises(ReplayError):
            replay(self.root, {"net_probe": "bad"})

    def test_replay_impossible_vector_raises(self):
        # 不存在 (unknown, unknown) 的根分支向量：cache_ping 不在根批次，
        # 而 net_probe/port_scan 的取值空间内没有双双 unknown 的组合。
        with self.assertRaises(ReplayError):
            replay(
                self.root,
                {"net_probe": "unknown", "port_scan": "unknown"},
            )

    def test_replay_string_and_enum_equivalent(self):
        observations = {"net_probe": "ok", "port_scan": "ok"}
        via_string = replay(self.root, observations, allow_partial=True)
        via_enum = replay(
            self.root,
            {"net_probe": Result.OK, "port_scan": Result.OK},
            allow_partial=True,
        )
        self.assertEqual(via_string.candidates, via_enum.candidates)
        # 该分区后还有 cache_ping 决策，因此停在内部节点。
        self.assertFalse(via_string.is_leaf)

    def test_replay_cheapest_trap_unknown_branch(self):
        root = plan(build_cheapest_trap())
        leaf = replay(root, {"deep_svc": "unknown"})
        self.assertEqual(leaf.status, "identified")
        self.assertEqual(leaf.candidates, ("dep_down",))


class SerializationTest(unittest.TestCase):
    def test_tree_is_json_serializable_round_trip(self):
        root = plan(build_interleaved_services())
        text = json.dumps(root.to_dict(), ensure_ascii=False)
        decoded = json.loads(text)
        self.assertEqual(decoded["status"], "decision")
        self.assertEqual(
            decoded["step"]["batch"], ["net_probe", "port_scan"]
        )
        self.assertTrue(decoded["step"]["is_parallel"])
        self.assertEqual(decoded["worst_remaining_cost"], 10)
        # 子分支以观测列表形式序列化，结果值只取三值枚举。
        allowed = {r.value for r in Result}
        for entry in decoded["children"]:
            for obs in entry["observations"]:
                self.assertIn(obs["result"], allowed)

    def test_ambiguous_leaf_serialization(self):
        root = plan(build_locked_ambiguity())
        decoded = json.loads(json.dumps(root.to_dict()))
        leaves = []

        def walk(node):
            if node["status"] in ("identified", "ambiguous"):
                leaves.append(node)
                return
            for entry in node["children"]:
                walk(entry["child"])

        walk(decoded)
        ambiguous = [n for n in leaves if n["status"] == "ambiguous"]
        self.assertEqual(len(ambiguous), 1)
        self.assertEqual(
            set(ambiguous[0]["ambiguous_candidates"]),
            {"net_bad", "net_bad_twin"},
        )


if __name__ == "__main__":
    unittest.main()
