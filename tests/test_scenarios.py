"""题面场景的端到端与交错验证（默认合成世界）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import support as S  # noqa: E402
import migration_lib as ml  # noqa: E402
from migration_lib import RefusalCode, Usage  # noqa: E402


class DefaultWorldEndToEndTests(unittest.TestCase):
    def test_full_narrative_plan_replay_credential(self):
        world = ml.build_default_world()
        request = world.build_request(chain_id="e2e")
        plan = ml.plan_migration(request)
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.total_cost, 6)

        chain = plan.materialize(world.build_builder())
        self.assertEqual(chain.hop_count(), 3)

        auth = world.build_authority()
        report = auth.replay(chain)
        self.assertTrue(report.ok, msg=[r.to_dict() for r in report.refusals])

        # 逐跳可证属性：每一跳都绑定源对象/版本/模板、互认、收紧、继承证明。
        self.assertEqual(len(report.hops), 3)
        for hop in report.hops:
            self.assertTrue(hop.ok)
            self.assertTrue(all(hop.checks.values()))
            self.assertEqual(hop.bound_ref, "custody-master-key@v1")
            self.assertEqual(len(hop.proofs_inherited), 2)
            self.assertIn(Usage.DECRYPT, hop.carried_usages)
            self.assertIn(Usage.SIGN, hop.carried_usages)
            self.assertTrue(hop.trust_mutual)

        cred = auth.issue_credential(chain)
        self.assertTrue(auth.verify_credential(cred))
        self.assertEqual(cred.target_device_id, "dev-target")
        self.assertEqual(len(cred.hop_claims), 3)
        # 最终设备（dev-target）从凭证中可读到两项历史证明的 id/种类。
        self.assertEqual(set(cred.proof_kinds),
                         {ml.PROOF_SENSITIVE_SINCE_CREATION,
                          ml.PROOF_NO_PLAINTEXT_EXPORT})

    def test_each_mandated_failure_mode_blocks_issuance_on_default_chain(self):
        world = ml.build_default_world()
        request = world.build_request(chain_id="matrix")
        chain = ml.plan_migration(request).materialize(world.build_builder())

        cases = [
            ("replay", lambda c: c, RefusalCode.ENVELOPE_REPLAYED, "reuse-authority"),
            ("version", lambda c: S.inject_version_mismatch(c, world, seq=2, new_version=2),
             RefusalCode.VERSION_MISMATCH, "fresh"),
            ("usage", lambda c: S.inject_usage_drop(c, world, seq=3, dropped=("decrypt",)),
             RefusalCode.REQUIRED_USAGE_DROPPED, "fresh"),
            ("ordinary", lambda c: S.inject_ordinary_import(c, seq=1),
             RefusalCode.HISTORY_PROOF_CHAIN_BROKEN, "fresh"),
        ]
        for name, mutate, expected_code, authority_mode in cases:
            with self.subTest(case=name):
                if authority_mode == "reuse-authority":
                    auth = world.build_authority()
                    auth.issue_credential(chain)  # 首次成功
                    bad = chain  # 同一链重放
                else:
                    bad = mutate(chain)
                    auth = world.build_authority()
                with self.assertRaises(ml.CredentialRefused) as ctx:
                    auth.issue_credential(bad)
                codes = [r.code for r in ctx.exception.refusals]
                self.assertIn(expected_code, codes,
                              msg=f"{name} 应包含 {expected_code}，实际 {codes}")


class InterleavedFaultTests(unittest.TestCase):
    def test_three_faults_in_one_chain_all_reported(self):
        world = ml.build_default_world()
        request = world.build_request(chain_id="interleaved")
        chain = ml.plan_migration(request).materialize(world.build_builder())

        # 跳1：普通导入（断证明链）；跳2：同名不同版本；跳3：丢掉必需用途。
        bad = S.inject_ordinary_import(chain, seq=1, sensitive_flag=True)
        bad = S.inject_version_mismatch(bad, world, seq=2, new_version=4)
        bad = S.inject_usage_drop(bad, world, seq=3, dropped=("decrypt",))

        auth = world.build_authority()
        report = auth.replay(bad)
        codes = report.codes()
        self.assertIn(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN.value, codes)
        self.assertIn(RefusalCode.VERSION_MISMATCH.value, codes)
        self.assertIn(RefusalCode.REQUIRED_USAGE_DROPPED.value, codes)
        # 替换中间封套会使下一跳哈希链不衔接（额外的链完整性拒绝）。
        self.assertIn(RefusalCode.PREV_HASH_MISMATCH.value, codes)
        self.assertFalse(report.ok)
        self.assertGreaterEqual(len(report.refusals), 4)

        with self.assertRaises(ml.CredentialRefused):
            auth.issue_credential(bad)

    def test_replay_and_version_mismatch_interleaved_via_shared_ledger(self):
        world = ml.build_default_world()
        request = world.build_request(chain_id="interleave-replay")
        chain = ml.plan_migration(request).materialize(world.build_builder())
        auth = world.build_authority()
        auth.issue_credential(chain)  # 台账已消费原始封套

        # 在已消费链上把跳1封套换成同名 v7 封套（id/nonce 不变 -> 同时命中重放）。
        bad = S.inject_version_mismatch(chain, world, seq=1, new_version=7)
        report = auth.replay(bad)
        self.assertTrue(report.has_code(RefusalCode.ENVELOPE_REPLAYED))
        self.assertTrue(report.has_code(RefusalCode.VERSION_MISMATCH))
        with self.assertRaises(ml.CredentialRefused):
            auth.issue_credential(bad)

    def test_sensitive_flag_cannot_substitute_for_history(self):
        """题面关键语义：普通导入即便把标记设为敏感也不继承证明。"""
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        bad = S.inject_ordinary_import(chain, sensitive_flag=True)
        replica = bad.steps[0].replica
        self.assertTrue(replica.sensitive)
        self.assertEqual(replica.proofs, ())
        report = S.fresh_authority(world).replay(bad)
        # 源对象的两项证明本身仍有效，但最终副本拿不到它们 -> 凭证不可签。
        self.assertEqual(len(report.verified_proof_ids), 2)
        self.assertFalse(report.credential_eligible)


if __name__ == "__main__":
    unittest.main(verbosity=2)
