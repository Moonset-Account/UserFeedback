"""规划器测试：最优性（与暴力枚举对拍）、约束边界与确定性。"""

import os
import sys
import unittest
from itertools import product

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import support as S  # noqa: E402
import migration_lib as ml  # noqa: E402
from migration_lib import Usage, plan_migration  # noqa: E402


def brute_force_min_cost(request: ml.MigrationRequest):
    """对小规模世界枚举所有简单设备路径 × 通道序列，返回 (cost, path) 最优。"""
    devices = {d.device_id: d for d in request.devices}
    src = request.source_device_id or request.source.holder_device_id
    dst = request.target_device_id
    required = frozenset(request.required_usages)
    best = None

    def edge_feasible(a_id, b_id, ch, usages):
        a, b = devices[a_id], devices[b_id]
        if not request.trust.mutually_recognize_devices(a, b):
            return None
        if not ch.accepts_template(b.template_id):
            return None
        new_usages = frozenset(usages & ch.allowed_usages)
        if not required <= new_usages:
            return None
        return new_usages

    def dfs(cur, path_devs, used_edges, usages, cost):
        nonlocal best
        if cur == dst:
            if required <= usages:
                if best is None or (cost, len(path_devs) - 1) < (best[0], len(best[1])):
                    best = (cost, tuple(used_edges))
            return
        for nxt in devices:
            if nxt == cur or nxt in path_devs:
                continue
            for ch in request.channels:
                new_usages = edge_feasible(cur, nxt, ch, usages)
                if new_usages is None:
                    continue
                edge = (cur, nxt, ch.channel_id, ch.cost)
                dfs(nxt, path_devs + [nxt], used_edges + [edge],
                    new_usages, cost + ch.cost)

    dfs(src, [src], [], frozenset(request.source.usages), 0)
    return best


class PlannerDefaultWorldTests(unittest.TestCase):
    def setUp(self):
        self.world = ml.build_default_world()
        self.request = self.world.build_request()

    def test_default_world_plan_is_feasible_and_expected(self):
        plan = plan_migration(self.request)
        self.assertTrue(plan.feasible, msg=plan.diagnostics)
        self.assertEqual(plan.total_cost, 6)
        self.assertEqual(plan.hop_count, 3)
        self.assertEqual(
            [(h.from_device_id, h.to_device_id, h.channel_id) for h in plan.hops],
            [
                ("dev-origin", "dev-relay-a", "ch-transit-shuttle"),
                ("dev-relay-a", "dev-relay-b", "ch-transit-shuttle"),
                ("dev-relay-b", "dev-target", "ch-fast"),
            ],
        )
        self.assertEqual([h.cost for h in plan.hops], [1, 1, 4])
        # 每跳都保留两项必需用途，且权限只收紧（源有 wrap/derive，通道也允许）。
        for h in plan.hops:
            self.assertIn(Usage.SIGN, h.carried_usages)
            self.assertIn(Usage.DECRYPT, h.carried_usages)
            self.assertTrue(h.carried_usages <= self.request.source.usages)
            attrs = h.provable_attributes
            self.assertEqual(attrs["binding"]["source_name"], "custody-master-key")
            self.assertEqual(attrs["binding"]["source_version"], 1)
            self.assertEqual(attrs["binding"]["template_id"],
                             self.world.device(h.to_device_id).template_id)
            self.assertTrue(attrs["trust"]["mutual_recognition"])
            self.assertIn("proof-sensitive-custody-master-key-v1",
                          attrs["proofs_inherited"])
            self.assertIn("proof-no-plaintext-export-custody-master-key-v1",
                          attrs["proofs_inherited"])

    def test_plan_matches_brute_force_optimum(self):
        plan = plan_migration(self.request)
        brute = brute_force_min_cost(self.request)
        self.assertIsNotNone(brute, "暴力枚举应存在可行链")
        self.assertEqual(plan.total_cost, brute[0])
        # 最优链的通道/设备序列代价与暴力最优一致即可（平局允许不同链）。
        self.assertEqual(sum(e[3] for e in brute[1]), plan.total_cost)

    def test_plan_is_deterministic(self):
        p1 = plan_migration(self.request)
        p2 = plan_migration(self.request)
        self.assertEqual(
            [(h.from_device_id, h.to_device_id, h.channel_id) for h in p1.hops],
            [(h.from_device_id, h.to_device_id, h.channel_id) for h in p2.hops],
        )
        self.assertEqual(p1.total_cost, p2.total_cost)

    def test_isolated_device_has_no_mutual_path(self):
        req = self.world.build_request(target_device_id="dev-isolated")
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        self.assertTrue(any("互认路径" in d for d in plan.diagnostics),
                        msg=plan.diagnostics)
        with self.assertRaises(ml.NoFeasibleChain):
            plan.require_feasible()

    def test_zero_hop_when_source_is_target(self):
        req = self.world.build_request(target_device_id="dev-origin")
        plan = plan_migration(req)
        self.assertTrue(plan.feasible, msg=plan.diagnostics)
        self.assertEqual(plan.hop_count, 0)
        self.assertEqual(plan.total_cost, 0)


class PlannerConstraintTests(unittest.TestCase):
    def test_direct_cheapest_compatible_channel_wins(self):
        world, req = S.make_two_device_world(channel_cost=3)
        plan = plan_migration(req)
        self.assertTrue(plan.feasible, msg=plan.diagnostics)
        self.assertEqual(plan.hop_count, 1)
        # ch-main 代价 3 且覆盖 sign+decrypt；ch-cheap-sign 代价 1 但丢 decrypt。
        self.assertEqual(plan.hops[0].channel_id, "ch-main")
        self.assertEqual(plan.total_cost, 3)

    def test_required_usage_not_covered_anywhere_is_infeasible(self):
        world, req = S.make_two_device_world(
            required=frozenset({Usage.SIGN, Usage.DECRYPT, Usage.WRAP}),
            channel_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
        )
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        self.assertTrue(any("必需用途" in d for d in plan.diagnostics))
        brute = brute_force_min_cost(req)
        self.assertIsNone(brute)

    def test_channel_stripping_required_usage_pruned(self):
        # 只有廉价窄通道时，必需 decrypt 被剪掉 -> 无可行链。
        world = ml.build_world_with_topology(
            domains=[("da", "A"), ("db", "B")],
            mutual_pairs=[("da", "db")],
            devices=[
                ml.Device("dev-a", "da", "tpl-a", "A"),
                ml.Device("dev-b", "db", "tpl-b", "B"),
            ],
            channels=[
                ml.WrapChannel(
                    channel_id="ch-narrow",
                    allowed_usages=frozenset({Usage.SIGN}),
                    recipient_templates=frozenset({"tpl-b"}),
                    cost=1, seal_key_id="seal:ch-narrow",
                ),
            ],
            proof_issuer="auth-toy", issuer_key=b"k",
        )
        source = world.build_source(
            name="k", version=1,
            usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            holder_device_id="dev-a",
        )
        req = ml.MigrationRequest(
            source=source, target_device_id="dev-b",
            required_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            devices=world.devices, channels=world.channels, trust=world.trust,
            proof_keyring=world.keyring,
        )
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)

    def test_template_mismatch_routes_through_matching_channel(self):
        # 两设备直连且互认，但廉价通道只接受 tpl-other；
        # 贵通道接受 tpl-b -> 规划必须选贵通道。
        world = ml.build_world_with_topology(
            domains=[("da", "A"), ("db", "B")],
            mutual_pairs=[("da", "db")],
            devices=[
                ml.Device("dev-a", "da", "tpl-a", "A"),
                ml.Device("dev-b", "db", "tpl-b", "B"),
            ],
            channels=[
                ml.WrapChannel(
                    channel_id="ch-cheap-wrong-template",
                    allowed_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
                    recipient_templates=frozenset({"tpl-other"}),
                    cost=1, seal_key_id="seal:cheap",
                ),
                ml.WrapChannel(
                    channel_id="ch-expensive-right-template",
                    allowed_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
                    recipient_templates=frozenset({"tpl-b"}),
                    cost=7, seal_key_id="seal:expensive",
                ),
            ],
            proof_issuer="auth-toy", issuer_key=b"k",
        )
        source = world.build_source(holder_device_id="dev-a")
        req = ml.MigrationRequest(
            source=source, target_device_id="dev-b",
            required_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            devices=world.devices, channels=world.channels, trust=world.trust,
            proof_keyring=world.keyring,
        )
        plan = plan_migration(req)
        self.assertTrue(plan.feasible, msg=plan.diagnostics)
        self.assertEqual(plan.hops[0].channel_id, "ch-expensive-right-template")
        self.assertEqual(plan.total_cost, 7)

    def test_no_mutual_recognition_is_infeasible(self):
        world, req = S.make_two_device_world(trust=False)
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        self.assertTrue(any("互认路径" in d for d in plan.diagnostics))

    def test_multi_hop_cheaper_than_direct_when_possible(self):
        # A->B 无互认；A->C、C->B 互认；中转通道极便宜。
        world = ml.build_world_with_topology(
            domains=[("da", "A"), ("dc", "C"), ("db", "B")],
            mutual_pairs=[("da", "dc"), ("dc", "db")],
            devices=[
                ml.Device("dev-a", "da", "tpl-a", "A"),
                ml.Device("dev-c", "dc", "tpl-c", "C"),
                ml.Device("dev-b", "db", "tpl-b", "B"),
            ],
            channels=[
                ml.WrapChannel(
                    channel_id="ch-hop",
                    allowed_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
                    recipient_templates=frozenset({"tpl-c", "tpl-b"}),
                    cost=1, seal_key_id="seal:hop",
                ),
            ],
            proof_issuer="auth-toy", issuer_key=b"k",
        )
        source = world.build_source(holder_device_id="dev-a")
        req = ml.MigrationRequest(
            source=source, target_device_id="dev-b",
            required_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            devices=world.devices, channels=world.channels, trust=world.trust,
            proof_keyring=world.keyring,
        )
        plan = plan_migration(req)
        self.assertTrue(plan.feasible, msg=plan.diagnostics)
        self.assertEqual([h.to_device_id for h in plan.hops],
                         ["dev-c", "dev-b"])
        self.assertEqual(plan.total_cost, 2)
        self.assertEqual(brute_force_min_cost(req)[0], 2)

    def test_missing_historical_proof_blocks_credential_plan(self):
        world, req = S.make_two_device_world(proofs=False)
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        joined = " ".join(plan.diagnostics)
        self.assertIn("sensitive_since_creation", joined)
        self.assertIn("no_plaintext_export", joined)

    def test_plaintext_export_permission_contradicts_proof(self):
        world, req = S.make_two_device_world(
            source_usages=frozenset(
                {Usage.SIGN, Usage.DECRYPT, Usage.EXPORT_PLAINTEXT}
            ),
        )
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        self.assertTrue(any("矛盾" in d for d in plan.diagnostics))

    def test_proof_subject_version_mismatch_blocked_at_plan(self):
        world, req = S.make_two_device_world(source_version=1)
        # 把证明主体改成 v2（签名仍用同一密钥，MAC 合法但主体不符）。
        source = req.source
        bad_proofs = tuple(
            ml.issue_historical_proof(
                proof_id=p.proof_id, kind=p.kind,
                subject_name=p.subject_name, subject_version=2,
                issuer=p.issuer, key=b"toy-issuer-key",
                issued_at=p.issued_at, statement=dict(p.statement),
            )
            for p in source.proofs
        )
        req = ml.MigrationRequest(
            source=ml.KeyObject(**{**source.__dict__, "proofs": bad_proofs}),
            target_device_id=req.target_device_id,
            required_usages=req.required_usages,
            devices=req.devices, channels=req.channels, trust=req.trust,
            proof_keyring=req.proof_keyring,
        )
        plan = plan_migration(req)
        self.assertFalse(plan.feasible)
        self.assertTrue(any("不一致" in d for d in plan.diagnostics))


if __name__ == "__main__":
    unittest.main(verbosity=2)
