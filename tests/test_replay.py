"""回放库测试：正常回放、逐跳可证属性与各类拒签情形。"""

import dataclasses
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import support as S  # noqa: E402
import migration_lib as ml  # noqa: E402
from migration_lib import RefusalCode, Usage  # noqa: E402


class HappyReplayTests(unittest.TestCase):
    def setUp(self):
        self.world, self.request = S.make_two_device_world()
        self.plan = ml.plan_migration(self.request)
        self.chain = self.plan.materialize(self.world.build_builder())
        self.auth = S.fresh_authority(self.world)

    def test_good_chain_replays_with_all_claims_verified(self):
        report = self.auth.replay(self.chain)
        self.assertTrue(report.ok, msg=[r.to_dict() for r in report.refusals])
        self.assertEqual(report.codes(), [])
        self.assertEqual(len(report.hops), 1)
        hop = report.hops[0]
        self.assertTrue(hop.ok)
        self.assertEqual(hop.import_kind, ml.ImportKind.TRUSTED)
        self.assertTrue(hop.trust_mutual)
        self.assertEqual(hop.bound_ref, "toy-key@v1")
        self.assertEqual(hop.template_id, "tpl-b")
        self.assertEqual(
            set(hop.checks),
            {
                "envelope_mac_valid", "channel_registered",
                "source_name_binding", "source_version_binding",
                "template_binding", "template_accepted_by_channel",
                "domains_mutually_recognized", "not_replayed_in_ledger",
                "sequence_contiguous", "prev_hash_linked",
                "usage_within_channel_policy", "permissions_only_tightened",
                "required_usages_retained", "sensitive_preserved",
                "import_state_matches_envelope", "proofs_inherited",
            },
        )
        self.assertTrue(all(hop.checks.values()))
        self.assertEqual(
            set(hop.proofs_inherited),
            {p.proof_id for p in self.request.source.proofs},
        )
        # 逐跳可证属性中必须包含关键声明。
        claims = hop.provable_attributes["verified_claims"]
        for expected in (
            "envelope_mac_valid",
            "source_name_binding",
            "source_version_binding",
            "template_binding",
            "domains_mutually_recognized",
            "permissions_only_tightened",
            "required_usages_retained",
            "sensitive_preserved",
            "proofs_inherited",
        ):
            self.assertIn(expected, claims)
        self.assertEqual(report.verified_proof_ids,
                         tuple(p.proof_id for p in self.request.source.proofs))
        self.assertEqual(set(report.final_usages),
                         {Usage.SIGN, Usage.DECRYPT, Usage.WRAP, Usage.DERIVE})

    def test_report_dict_is_serializable(self):
        import json
        report = self.auth.replay(self.chain)
        text = json.dumps(report.to_dict(), ensure_ascii=False)
        self.assertIn("toy-key@v1", text)


class OrdinaryImportTests(unittest.TestCase):
    def test_ordinary_import_with_sensitive_flag_loses_proofs(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        # 普通导入：标记照样设为敏感，但证明不继承。
        bad_chain = S.inject_ordinary_import(chain, seq=1, sensitive_flag=True)
        step = bad_chain.steps[0]
        self.assertTrue(step.replica.sensitive)  # 标记确实被设为敏感
        self.assertEqual(step.replica.proofs, ())
        self.assertEqual(step.received_proofs, ())

        auth = S.fresh_authority(world)
        report = auth.replay(bad_chain)
        self.assertFalse(report.ok)
        self.assertTrue(report.has_code(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN))
        hop = report.hops[0]
        self.assertEqual(hop.import_kind, ml.ImportKind.ORDINARY)
        self.assertEqual(hop.proofs_inherited, ())
        self.assertFalse(hop.checks["proofs_inherited"])

        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(bad_chain)
        codes = [r.code for r in ctx.exception.refusals]
        self.assertIn(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN, codes)


class ReplayAttackTests(unittest.TestCase):
    def test_same_chain_second_issuance_is_old_envelope_replay(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        auth = S.fresh_authority(world)

        cred1 = auth.issue_credential(chain)
        self.assertTrue(auth.verify_credential(cred1))

        # 同一链（含同一批封套/nonce）再次签放 -> 旧封套重放。
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(chain)
        self.assertTrue(
            any(r.code == RefusalCode.ENVELOPE_REPLAYED for r in ctx.exception.refusals),
            msg=[r.to_dict() for r in ctx.exception.refusals],
        )

    def test_ledger_lookup_detects_previously_consumed_envelope(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        ledger = ml.ReplayLedger()
        ledger.commit_chain(chain)  # 模拟该封套已在先前会话消费
        verifier = ml.ReplayVerifier(
            trust=world.trust, keyring=world.keyring,
            devices=world.devices, channels=world.channels, ledger=ledger,
        )
        report = verifier.verify(chain)
        self.assertTrue(report.has_code(RefusalCode.ENVELOPE_REPLAYED))
        self.assertTrue(report.has_code(RefusalCode.NONCE_REUSED))

    def test_ledger_snapshot_roundtrip(self):
        ledger = ml.ReplayLedger(
            seen_envelope_ids={"env-1"}, seen_nonces={"nonce-1"}
        )
        restored = ml.ReplayLedger.from_snapshot(ledger.snapshot())
        self.assertEqual(restored.seen_envelope_ids, {"env-1"})
        self.assertEqual(restored.seen_nonces, {"nonce-1"})


class VersionAndBindingTests(unittest.TestCase):
    def test_same_name_different_version_refuses_credential(self):
        world, request = S.make_two_device_world(source_version=1)
        chain = S.build_good_chain(world, request)
        # 挪用一份同名 v2 的合法封套（MAC 用通道密钥重算）。
        bad_chain = S.inject_version_mismatch(chain, world, seq=1, new_version=2)
        auth = S.fresh_authority(world)
        report = auth.replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.VERSION_MISMATCH),
                        msg=report.codes())
        # MAC 本身合法，因此不应出现 MAC 错误。
        self.assertFalse(report.has_code(RefusalCode.ENVELOPE_MAC_INVALID))
        with self.assertRaises(ml.CredentialRefused) as ctx:
            auth.issue_credential(bad_chain)
        self.assertIn(RefusalCode.VERSION_MISMATCH,
                      [r.code for r in ctx.exception.refusals])

    def test_name_mismatch_refuses(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        bad_chain = S.inject_name_mismatch(chain, world)
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.NAME_MISMATCH))
        self.assertFalse(report.credential_eligible)

    def test_tampered_binding_without_reseal_fails_mac(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        bad_chain = S.inject_tampered_mac(chain)
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.ENVELOPE_MAC_INVALID))
        self.assertTrue(report.has_code(RefusalCode.TEMPLATE_MISMATCH))

    def test_valid_mac_but_unknown_template_rejected(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        bad_chain = S._replace_envelope(
            chain, 1, world.keyring, world.channels, template_id="tpl-rogue"
        )
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.TEMPLATE_MISMATCH))
        self.assertTrue(report.has_code(RefusalCode.TEMPLATE_NOT_ACCEPTED_BY_CHANNEL))
        self.assertFalse(report.has_code(RefusalCode.ENVELOPE_MAC_INVALID))


class UsageTighteningTests(unittest.TestCase):
    def test_midchain_drop_required_usage_refuses_credential(self):
        world, request = S.make_two_device_world(
            required=frozenset({Usage.SIGN, Usage.DECRYPT}),
        )
        chain = S.build_good_chain(world, request)
        bad_chain = S.inject_usage_drop(chain, world, seq=1, dropped=("decrypt",))
        auth = S.fresh_authority(world)
        report = auth.replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.REQUIRED_USAGE_DROPPED),
                        msg=report.codes())
        # 收窄本身是合法收紧，不应报放宽；MAC 已重算也不应报错。
        self.assertFalse(report.has_code(RefusalCode.PERMISSION_WIDENED))
        self.assertFalse(report.has_code(RefusalCode.ENVELOPE_MAC_INVALID))
        with self.assertRaises(ml.CredentialRefused):
            auth.issue_credential(bad_chain)

    def test_permission_widening_detected(self):
        world, request = S.make_two_device_world(
            source_usages=frozenset({Usage.SIGN}),
            required=frozenset({Usage.SIGN}),
            channel_usages=frozenset({Usage.SIGN, Usage.DECRYPT}),
        )
        chain = S.build_good_chain(world, request)
        # 构造一个把 decrypt 加宽携带的封套（违反“复制只能收紧”）。
        bad_chain = S._replace_envelope(
            chain, 1, world.keyring, world.channels,
            carried_usages=("sign", "decrypt"),
        )
        step = bad_chain.steps[0]
        bad_chain = S._replace_step(
            bad_chain, 1,
            replica=dataclasses.replace(step.replica,
                                        usages=frozenset({"sign", "decrypt"})),
        )
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.PERMISSION_WIDENED))

    def test_channel_policy_violation_detected(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        # ch-main 允许 sign/decrypt/wrap/derive；塞入 export_plaintext 且
        # 同时相对源集合... 源含这些但不含 export；构造携带 export。
        bad_chain = S._replace_envelope(
            chain, 1, world.keyring, world.channels,
            carried_usages=("sign", "export_plaintext"),
        )
        step = bad_chain.steps[0]
        bad_chain = S._replace_step(
            bad_chain, 1,
            replica=dataclasses.replace(
                step.replica, usages=frozenset({"sign", "export_plaintext"})
            ),
        )
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.USAGE_NOT_ALLOWED_BY_CHANNEL))
        self.assertTrue(report.has_code(RefusalCode.PERMISSION_WIDENED))


class TrustAndProofTests(unittest.TestCase):
    def test_missing_mutual_recognition_blocks_inheritance(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        # 回放方使用一份没有互认边的信任注册表（策略变更/域关系撤销）。
        bare_trust = ml.TrustRegistry(
            domains=[ml.TrustDomain("da", "A"), ml.TrustDomain("db", "B")],
            mutual_pairs=[],
        )
        verifier = ml.ReplayVerifier(
            trust=bare_trust, keyring=world.keyring,
            devices=world.devices, channels=world.channels,
        )
        report = verifier.verify(chain)
        self.assertTrue(report.has_code(RefusalCode.TRUST_NOT_MUTUAL))
        self.assertTrue(report.has_code(RefusalCode.HISTORY_PROOF_CHAIN_BROKEN))

    def test_tampered_historical_proof_mac_rejected(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        # 篡改源对象上的证明声明但不重算 MAC。
        tampered_proofs = tuple(
            dataclasses.replace(
                p,
                statement={**dict(p.statement), "sensitive": False},
            )
            if p.kind == ml.PROOF_SENSITIVE_SINCE_CREATION
            else p
            for p in chain.source.proofs
        )
        tampered_source = dataclasses.replace(chain.source, proofs=tampered_proofs)
        bad_chain = dataclasses.replace(chain, source=tampered_source)
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.PROOF_MAC_INVALID))
        self.assertFalse(report.credential_eligible)

    def test_unknown_channel_rejected(self):
        world, request = S.make_two_device_world()
        chain = S.build_good_chain(world, request)
        bad_chain = S._replace_envelope(
            chain, 1, world.keyring, world.channels, channel_id="ch-ghost"
        )
        report = S.fresh_authority(world).replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.ENVELOPE_UNKNOWN_CHANNEL))


class ChainingTests(unittest.TestCase):
    def test_broken_prev_hash_link_detected(self):
        world = ml.build_default_world()
        req = world.build_request(chain_id="chain-link")
        plan = ml.plan_migration(req)
        chain = plan.materialize(world.build_builder())
        self.assertEqual(chain.hop_count(), 3)
        # 替换第 2 跳封套但不重算后续链接：把第 2 跳 nonce 改掉并重密封，
        # 第 3 跳的 prev_hash 仍指向旧摘要 -> 链接断裂。
        bad_chain = S._replace_envelope(
            chain, 2, world.keyring, world.channels, nonce="tampered-nonce"
        )
        report = world.build_authority().replay(bad_chain)
        self.assertTrue(report.has_code(RefusalCode.PREV_HASH_MISMATCH),
                        msg=report.codes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
