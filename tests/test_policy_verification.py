"""端到端策略路径核验测试。

覆盖：
* 正常显式策略链与完整策略步骤；
* 通配策略、跨机构映射、显式策略宽限三种额度的 0/1/n 边界；
* 自签名义密钥接替只继承收紧、不重置额度；
* 缺中间凭证、映射被抑制、明确无资格三类失败；
* 题面重点：两条中间链分别满足一半条件、不能合为一条。
"""

import unittest

try:  # python3 -I -m unittest discover -s tests 时 tests/ 是顶层目录
    import _bootstrap  # type: ignore  # noqa: F401
except ImportError:  # 按包方式运行时
    from tests import _bootstrap  # noqa: F401

from policy_path import (
    ANY_POLICY,
    Budgets,
    Cert,
    PolicyConstraints,
    Reason,
    Status,
    TrustAnchor,
    verify,
)


def cert(cid, subject, issuer, policies=(), mappings=(), constraints=None):
    return Cert(
        cert_id=cid,
        subject=subject,
        issuer=issuer,
        policies=frozenset(policies),
        mappings=tuple(mappings),
        constraints=constraints,
    )


ANCHOR = TrustAnchor(name="ROOT", policies=frozenset({"P1", "P2"}))
OPEN = Budgets(any_policy=8, policy_mapping=8, explicit_grace=8)


class HappyPathTests(unittest.TestCase):
    def test_explicit_chain_records_full_steps(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid", "MID", "ROOT", policies=("P1", "P2")),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], OPEN)
        self.assertEqual(report.status, Status.QUALIFIED)
        self.assertTrue(report.all_satisfied)
        self.assertEqual(len(report.qualified), 1)
        q = report.qualified[0]
        self.assertEqual(q.required_policy, "P1")
        self.assertEqual(q.chain, ("mid", "leaf"))
        self.assertEqual(q.leaf_policy, "P1")
        self.assertEqual(len(q.steps), 2)
        self.assertEqual(
            [s.cert_id for s in q.steps], ["mid", "leaf"]
        )
        for step in q.steps:
            self.assertFalse(step.self_issued)
            self.assertEqual(
                step.budgets_before.any_policy - step.budgets_after.any_policy, 1
            )
        # 沿途保留根策略与当前策略的对应。
        match = q.steps[0].matches[0]
        self.assertEqual(match.root_policy, "P1")
        self.assertEqual(match.previous_policy, "P1")
        self.assertEqual(match.matched_policy, "P1")
        self.assertIsNone(match.via_mapping)
        self.assertFalse(match.used_wildcard)

    def test_each_candidate_chain_expands_independently(self):
        # 两条链额度状态互不影响：各自从同一初始额度独立展开。
        certs = [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid-a", "MID", "ROOT-A", policies=("P1",)),
            cert("mid-b", "MID", "ROOT-B", policies=("P1",)),
            cert("root-a", "ROOT-A", "ROOT", policies=("P1",)),
            cert("root-b", "ROOT-B", "ROOT", policies=("P1",)),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], OPEN)
        self.assertEqual(report.status, Status.QUALIFIED)
        self.assertEqual(len(report.candidate_chains), 2)
        # 两条候选链长度相同，取确定性排序的第一条。
        self.assertEqual(report.qualified[0].chain, report.candidate_chains[0])


class WildcardBudgetTests(unittest.TestCase):
    def test_wildcard_consumes_one_layer_then_explicit_closes(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid", "MID", "ROOT", policies=(ANY_POLICY,)),
        ]
        # 一层通配需要 any_policy >= 1。
        ok = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(1, 8, 8))
        self.assertEqual(ok.status, Status.QUALIFIED)
        wildcard_step = ok.qualified[0].steps[0]
        self.assertTrue(wildcard_step.matches[0].used_wildcard)
        self.assertFalse(wildcard_step.wildcard_inhibited)

    def test_wildcard_budget_zero_inhibits_any_policy(self):
        certs = [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid", "MID", "ROOT", policies=(ANY_POLICY,)),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(0, 8, 8))
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        self.assertEqual(report.reason, Reason.ANY_POLICY_INHIBITED)
        (_, reasons), = report.chain_failures
        self.assertIn(Reason.ANY_POLICY_INHIBITED, reasons)

    def test_wildcard_keeps_current_policy_identity(self):
        # anyPolicy 兜底不改变当前策略，因此终点仍是根策略 P1。
        certs = [
            cert("leaf", "LEAF", "ROOT", policies=(ANY_POLICY,)),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(1, 8, 8))
        self.assertEqual(report.qualified[0].leaf_policy, "P1")


class MappingBudgetTests(unittest.TestCase):
    def test_cross_org_mapping_allowed_within_budget(self):
        certs = [
            cert(
                "leaf",
                "LEAF",
                "MID",
                policies=("Q",),
                mappings=(("P1", "Q"),),
            ),
            cert("mid", "MID", "ROOT", policies=("P1",)),
        ]
        # mid 是普通下级层，先消耗一层映射额度；叶层映射仍需额度 > 0。
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 2, 8))
        self.assertEqual(report.status, Status.QUALIFIED)
        q = report.qualified[0]
        self.assertEqual(q.leaf_policy, "Q")
        mapping_match = q.steps[1].matches[0]
        self.assertEqual(mapping_match.via_mapping, ("P1", "Q"))
        self.assertFalse(mapping_match.used_wildcard)

    def test_mapping_suppressed_when_budget_zero(self):
        certs = [
            cert(
                "leaf",
                "LEAF",
                "ROOT",
                policies=("Q",),
                mappings=(("P1", "Q"),),
            ),
        ]
        # 直连链：初始映射额度为 0，叶层声明的映射立即被抑制。
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 0, 8))
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        self.assertEqual(report.reason, Reason.MAPPING_SUPPRESSED)
        (chain, reasons), = report.chain_failures
        self.assertEqual(chain, ("leaf",))
        self.assertIn(Reason.MAPPING_SUPPRESSED, reasons)

    def test_suppressed_mapping_recorded_on_step(self):
        from policy_path.verifier import expand_chain

        leaf = cert(
            "leaf", "LEAF", "MID", policies=("Q",), mappings=(("P1", "Q"),)
        )
        mid = cert("mid", "MID", "ROOT", policies=("P1",))
        expansion = expand_chain(
            ANCHOR, [mid, leaf], Budgets(any_policy=8, policy_mapping=0,
                                         explicit_grace=8)
        )
        self.assertEqual(
            expansion.steps[1].suppressed_mappings, (("P1", "Q"),)
        )

    def test_mapping_budget_consumed_per_normal_layer(self):
        # 三层普通下级，初始映射额度 2：前两层消耗后第三层映射被抑制。
        certs = [
            cert(
                "leaf",
                "LEAF",
                "MID2",
                policies=("Q2",),
                mappings=(("Q1", "Q2"),),
            ),
            cert(
                "mid2",
                "MID2",
                "MID1",
                policies=("Q1",),
                mappings=(("P1", "Q1"),),
            ),
            cert("mid1", "MID1", "ROOT", policies=("P1",)),
        ]
        blocked = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 2, 8))
        self.assertEqual(blocked.reason, Reason.MAPPING_SUPPRESSED)
        allowed = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 3, 8))
        self.assertEqual(allowed.status, Status.QUALIFIED)
        self.assertEqual(allowed.qualified[0].leaf_policy, "Q2")


class ExplicitGraceTests(unittest.TestCase):
    def test_grace_zero_rejects_wildcard_only_layer(self):
        certs = [
            cert("leaf", "LEAF", "ROOT", policies=(ANY_POLICY,)),
        ]
        report = verify(
            certs, ANCHOR, "LEAF", ["P1"], Budgets(1, 8, 0)
        )
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        self.assertEqual(report.reason, Reason.EXPLICIT_POLICY_REQUIRED)

    def test_grace_zero_allows_explicit_layer(self):
        certs = [
            cert("leaf", "LEAF", "ROOT", policies=("P1",)),
        ]
        report = verify(
            certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 8, 0)
        )
        self.assertEqual(report.status, Status.QUALIFIED)

    def test_grace_one_then_required(self):
        # 第一层通配（消耗一次宽限），第二层必须显式。
        certs = [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid", "MID", "ROOT", policies=(ANY_POLICY,)),
        ]
        ok = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(8, 8, 1))
        self.assertEqual(ok.status, Status.QUALIFIED)

        certs2 = [
            cert("leaf", "LEAF", "MID", policies=(ANY_POLICY,)),
            cert("mid", "MID", "ROOT", policies=(ANY_POLICY,)),
        ]
        blocked = verify(certs2, ANCHOR, "LEAF", ["P1"], Budgets(8, 8, 1))
        self.assertEqual(blocked.reason, Reason.EXPLICIT_POLICY_REQUIRED)


class SelfIssuedRolloverTests(unittest.TestCase):
    def _certs(self, rollover_constraints=None):
        return [
            cert("leaf", "LEAF", "MID", policies=("P1",)),
            cert("mid", "MID", "ROOT", policies=(ANY_POLICY,)),
            cert(
                "root-new",
                "ROOT",
                "ROOT",
                policies=(ANY_POLICY,),
                constraints=rollover_constraints,
            ),
        ]

    def test_rollover_does_not_consume_budget(self):
        from policy_path.verifier import expand_chain

        certs = self._certs()
        by_id = {c.cert_id: c for c in certs}
        # 带接替的链多一层 anyPolicy：自签层若误消耗额度，则只需 1 个通配
        # 额度的链会在普通层 mid 之后耗尽，叶层通配被抑制。
        expansion = expand_chain(
            ANCHOR,
            [by_id["root-new"], by_id["mid"], by_id["leaf"]],
            Budgets(any_policy=1, policy_mapping=8, explicit_grace=8),
        )
        # P1 轨道：接替层不消耗 -> mid 使用唯一通配额度 -> leaf 显式 P1 收尾。
        self.assertEqual(expansion.terminal, {"P1": "P1"})
        # P2 轨道在叶层因策略不匹配终止（叶证书只列明 P1），属明确无资格。
        self.assertIn(Reason.POLICY_MISMATCH, expansion.dead_reasons)
        first = expansion.steps[0]
        self.assertTrue(first.self_issued)
        self.assertEqual(first.budgets_before, first.budgets_after)
        second = expansion.steps[1]
        self.assertFalse(second.self_issued)
        self.assertEqual(
            second.budgets_before.any_policy - second.budgets_after.any_policy, 1
        )
        third = expansion.steps[2]
        self.assertEqual(third.budgets_after.any_policy, 0)
        # verify 层面两条候选链都能保住 P1，资格仍被认可。
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(1, 8, 8))
        self.assertEqual(report.status, Status.QUALIFIED)
        self.assertEqual(len(report.candidate_chains), 2)

    def test_rollover_can_only_tighten(self):
        # 自签凭证把通配额度收紧到 0：随后的普通通配层立即被抑制，
        # 而不带接替的候选链仍然合格。
        certs = self._certs(
            PolicyConstraints(inhibit_any_policy=0)
        )
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(5, 8, 8))
        self.assertEqual(report.status, Status.QUALIFIED)
        # 带接替的链出现在失败列表中，原因是通配被抑制。
        failed_chains = {chain: reasons for chain, reasons in
                         report.chain_failures}
        self.assertIn(
            ("root-new", "mid", "leaf"), failed_chains
        )
        self.assertIn(
            Reason.ANY_POLICY_INHIBITED,
            failed_chains[("root-new", "mid", "leaf")],
        )

    def test_rollover_cannot_reset_zero_budget(self):
        # 初始通配额度就是 0；自签层即使声明一个很大的值也不能放松。
        certs = self._certs(
            PolicyConstraints(inhibit_any_policy=99)
        )
        report = verify(certs, ANCHOR, "LEAF", ["P1"], Budgets(0, 8, 8))
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        for _, reasons in report.chain_failures:
            self.assertIn(Reason.ANY_POLICY_INHIBITED, reasons)


class FailureClassificationTests(unittest.TestCase):
    def test_missing_intermediate_status(self):
        certs = [
            cert("leaf", "LEAF", "GHOST", policies=("P1",)),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], OPEN)
        self.assertEqual(report.status, Status.MISSING_INTERMEDIATE)
        self.assertEqual(report.reason, Reason.MISSING_INTERMEDIATE)
        self.assertEqual(report.qualified, ())
        self.assertEqual(report.missing_links[0].issuer, "GHOST")

    def test_explicit_policy_mismatch_is_not_qualified(self):
        certs = [
            cert("leaf", "LEAF", "ROOT", policies=("OTHER",)),
        ]
        report = verify(certs, ANCHOR, "LEAF", ["P1"], OPEN)
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        self.assertEqual(report.reason, Reason.POLICY_MISMATCH)

    def test_required_root_policy_absent_is_rejected_at_input(self):
        anchor = TrustAnchor(name="ROOT", policies=frozenset({"P1"}))
        certs = [cert("leaf", "LEAF", "ROOT", policies=("P1",))]
        report = verify(certs, anchor, "LEAF", ["P9"], OPEN)
        self.assertEqual(report.status, Status.NOT_QUALIFIED)
        self.assertEqual(report.reason, Reason.POLICY_MISMATCH)

    def test_empty_required_rejected(self):
        with self.assertRaises(ValueError):
            verify([], ANCHOR, "LEAF", [], OPEN)

    def test_duplicate_required_deduped(self):
        certs = [cert("leaf", "LEAF", "ROOT", policies=("P1",))]
        report = verify(certs, ANCHOR, "LEAF", ["P1", "P1"], OPEN)
        self.assertEqual(report.required_policies, ("P1",))
        self.assertEqual(len(report.qualified), 1)

    def test_wildcard_required_rejected(self):
        with self.assertRaises(ValueError):
            verify([], ANCHOR, "LEAF", [ANY_POLICY], OPEN)

    def test_negative_budget_rejected(self):
        with self.assertRaises(ValueError):
            Budgets(any_policy=1, policy_mapping=1, explicit_grace=-1)

    def test_budget_rejects_bool(self):
        with self.assertRaises(TypeError):
            Budgets(any_policy=False, policy_mapping=1, explicit_grace=1)  # type: ignore[arg-type]


class TwoHalvesCannotMergeTests(unittest.TestCase):
    """题面重点：菱形中两条中间链各自只满足一半客户端条件。"""

    def _build(self):
        # 分支 A：只承载 P1（在 mid-a 处丢失 P2）。
        # 分支 B：只承载 P2（在 mid-b 处丢失 P1）。
        certs = [
            cert(
                "leaf",
                "LEAF",
                "MID",
                policies=("P1", "P2"),
            ),
            cert("mid-a", "MID", "ROOT-A", policies=("P1",)),
            cert("mid-b", "MID", "ROOT-B", policies=("P2",)),
            cert("root-a", "ROOT-A", "ROOT", policies=("P1", "P2")),
            cert("root-b", "ROOT-B", "ROOT", policies=("P1", "P2")),
        ]
        return certs

    def test_each_chain_covers_only_one_half(self):
        report = verify(self._build(), ANCHOR, "LEAF", ["P1", "P2"], OPEN)
        self.assertEqual(report.status, Status.QUALIFIED)
        # 两项资格分别由不同候选链认可。
        by_policy = {q.required_policy: q for q in report.qualified}
        self.assertEqual(set(by_policy), {"P1", "P2"})
        self.assertEqual(by_policy["P1"].chain, ("root-a", "mid-a", "leaf"))
        self.assertEqual(by_policy["P2"].chain, ("root-b", "mid-b", "leaf"))
        # 没有任何一条链同时认可两项资格——两半不能合为一条。
        self.assertFalse(report.single_chain_covers_all)
        for q in report.qualified:
            self.assertFalse(q.all_required_satisfied_in_this_chain)
        # 但从客户端整体看，两项资格都被覆盖（各来自一条链）。
        self.assertTrue(report.all_satisfied)

    def test_other_half_is_recorded_as_failure(self):
        report = verify(self._build(), ANCHOR, "LEAF", ["P1", "P2"], OPEN)
        failed = {chain: reasons for chain, reasons in report.chain_failures}
        # 每条链都因另一半资格无法衔接而留有明确无资格记录，
        # 即使它本身认可了其中一项资格——两半不能合为一条。
        self.assertEqual(
            set(failed),
            {
                ("root-a", "mid-a", "leaf"),
                ("root-b", "mid-b", "leaf"),
            },
        )
        for reasons in failed.values():
            self.assertIn(Reason.POLICY_MISMATCH, reasons)

    def test_single_requirement_still_qualifies(self):
        report = verify(self._build(), ANCHOR, "LEAF", ["P1"], OPEN)
        self.assertEqual(report.status, Status.QUALIFIED)
        self.assertEqual(len(report.qualified), 1)
        self.assertTrue(report.single_chain_covers_all)


if __name__ == "__main__":
    unittest.main()
