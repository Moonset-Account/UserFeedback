"""最终迁移凭证测试：签发内容、MAC 校验与拒签语义。"""

import dataclasses
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import support as S  # noqa: E402
import migration_lib as ml  # noqa: E402
from migration_lib import RefusalCode, Usage  # noqa: E402


class CredentialIssuanceTests(unittest.TestCase):
    def setUp(self):
        self.world = ml.build_default_world()
        self.request = self.world.build_request(chain_id="cred-chain")
        self.plan = ml.plan_migration(self.request)
        self.chain = self.plan.materialize(self.world.build_builder())
        self.auth = self.world.build_authority()

    def test_credential_issued_with_full_hop_claims(self):
        cred = self.auth.issue_credential(self.chain)
        self.assertEqual(cred.chain_id, "cred-chain")
        self.assertEqual(cred.authority_id, self.world.authority_id)
        self.assertEqual(cred.target_device_id, "dev-target")
        self.assertEqual(cred.object_name, "custody-master-key")
        self.assertEqual(cred.object_version, 1)
        self.assertEqual(cred.source_ref, "custody-master-key@v1")
        self.assertEqual(set(cred.required_usages), {Usage.SIGN, Usage.DECRYPT})
        self.assertIn(Usage.SIGN, cred.final_usages)
        self.assertIn(Usage.DECRYPT, cred.final_usages)
        self.assertEqual(len(cred.proof_ids), 2)
        self.assertEqual(
            set(cred.proof_kinds),
            {ml.PROOF_SENSITIVE_SINCE_CREATION, ml.PROOF_NO_PLAINTEXT_EXPORT},
        )
        self.assertEqual(len(cred.hop_claims), 3)
        for claim in cred.hop_claims:
            self.assertTrue(claim["ok"])
            self.assertIn("bound_ref", claim)
            self.assertIn("template_id", claim)
            self.assertTrue(claim["trust_mutual"])
            self.assertEqual(len(claim["proofs_inherited"]), 2)
        self.assertTrue(self.auth.verify_credential(cred))

    def test_credential_is_json_serializable_and_self_describing(self):
        cred = self.auth.issue_credential(self.chain)
        text = json.dumps(cred.to_dict(), ensure_ascii=False)
        payload = json.loads(text)
        self.assertEqual(payload["mac"], cred.mac)
        self.assertEqual(len(payload["hop_claims"]), 3)

    def test_tampered_credential_fails_verification(self):
        cred = self.auth.issue_credential(self.chain)
        tampered = dataclasses.replace(
            cred, target_device_id="dev-isolated",
            final_usages=("sign", "decrypt", "export_plaintext"),
        )
        self.assertFalse(self.auth.verify_credential(tampered))
        # 原凭证仍有效。
        self.assertTrue(self.auth.verify_credential(cred))

    def test_refused_chain_issues_nothing_and_does_not_consume_ledger(self):
        bad_chain = S.inject_usage_drop(self.chain, self.world, seq=3,
                                        dropped=("decrypt",))
        # 第 3 跳是 dev-relay-b -> dev-target（ch-fast，携带全集）。
        with self.assertRaises(ml.CredentialRefused) as ctx:
            self.auth.issue_credential(bad_chain)
        self.assertTrue(
            any(r.code == RefusalCode.REQUIRED_USAGE_DROPPED
                for r in ctx.exception.refusals)
        )
        # 拒签不应消费任何封套：原链仍可正常签发（台账未被失败尝试污染）。
        cred = self.auth.issue_credential(self.chain)
        self.assertTrue(self.auth.verify_credential(cred))

    def test_credential_for_zero_hop_chain(self):
        world, request = S.make_two_device_world()
        source = world.build_source(holder_device_id="dev-a")
        chain = ml.MigrationChain(
            chain_id="zero-hop",
            source=source,
            target_device_id="dev-a",
            required_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
            steps=(),
            created_at=request.created_at,
        )
        auth = S.fresh_authority(world)
        report = auth.replay(chain)
        self.assertTrue(report.ok, msg=report.codes())
        cred = auth.issue_credential(chain)
        self.assertEqual(cred.hop_claims, ())
        self.assertEqual(cred.target_device_id, "dev-a")
        self.assertTrue(auth.verify_credential(cred))


class CredentialRefusalMatrixTests(unittest.TestCase):
    """题面点名的三类“不能签出”情形在凭证层的统一断言。"""

    def _authority_chain(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        return world, S.fresh_authority(world), chain

    def test_old_envelope_replay_blocks_credential(self):
        world, auth, chain = self._authority_chain()
        auth.issue_credential(chain)  # 首次成功并消费台账
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(chain)
        self.assertIn(RefusalCode.ENVELOPE_REPLAYED,
                      [r.code for r in ctx.exception.refusals])

    def test_same_name_different_version_blocks_credential(self):
        world, auth, chain = self._authority_chain()
        bad = S.inject_version_mismatch(chain, world, new_version=9)
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(bad)
        self.assertIn(RefusalCode.VERSION_MISMATCH,
                      [r.code for r in ctx.exception.refusals])

    def test_midchain_required_usage_tightening_blocks_credential(self):
        world, auth, chain = self._authority_chain()
        bad = S.inject_usage_drop(chain, world, dropped=("decrypt",))
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(bad)
        self.assertIn(RefusalCode.REQUIRED_USAGE_DROPPED,
                      [r.code for r in ctx.exception.refusals])

    def test_ordinary_import_blocks_credential_even_if_sensitive_flag_set(self):
        world, auth, chain = self._authority_chain()
        bad = S.inject_ordinary_import(chain, sensitive_flag=True)
        self.assertTrue(bad.steps[0].replica.sensitive)
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(bad)
        codes = [r.code for r in ctx.exception.refusals]
        self.assertIn(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN, codes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
