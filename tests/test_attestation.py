"""签认核查引擎的单元测试（合成数据，无网络、无外部依赖）。

覆盖：
* 正常签认流程（整组、部分字段、多张读回）；
* 字段更正后同组旧确认作废、不相关组保留；
* 生效版本不一致、读回内容不符；
* 代理更换 + 再确认策略（全组/配置组/无/函数策略/本人与代办人）；
* 孤儿确认、重复 id、未知组/字段等异常；
* 跨终端交错、乱序确认、同刻决胜、输入顺序无关；
* 纯函数性质（不改输入、输出确定）。
"""

from __future__ import annotations

import os
import sys
import unittest

# 保证在任意调用目录、以及 python -I 场景下都能导入工作区里的包。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attestation import (  # noqa: E402
    CONFIRMATION_ORPHAN,
    CONFIRMATION_VALID,
    CONFIRMATION_VOID,
    EVIDENCE_CONTENT_MISMATCH,
    EVIDENCE_CURRENT,
    EVIDENCE_STALE_VERSION,
    EVIDENCE_SUPERSEDED_BY_CORRECTION,
    EVIDENCE_UNKNOWN_FIELD,
    REASON_CONFIRMATION_BEFORE_READBACK,
    REASON_CONTENT_MISMATCH,
    REASON_CORRECTION,
    REASON_NOT_PRINCIPAL,
    REASON_ORPHAN_READBACK,
    REASON_STALE_VERSION,
    AgentChange,
    AllGroupsReconfirmation,
    CallableReconfirmationPolicy,
    ConfiguredGroupsReconfirmation,
    ConfirmationReceipt,
    FieldCorrection,
    FieldGroup,
    FieldSpec,
    NoReconfirmation,
    ReadbackReceipt,
    verify,
    verify_events,
)


def make_groups() -> list[FieldGroup]:
    return [
        FieldGroup(
            group_id="g1",
            principal_id="visitor-1",
            fields=(
                FieldSpec("name", "姓名", "张三"),
                FieldSpec("id_no", "证件号", "X-001"),
            ),
        ),
        FieldGroup(
            group_id="g2",
            principal_id="visitor-2",
            fields=(FieldSpec("address", "地址", "北京"),),
        ),
    ]


def rb(
    receipt_id: str,
    group_id: str,
    field_id: str,
    value: str,
    at: int,
    terminal: str = "T-A",
    version: int = 1,
) -> ReadbackReceipt:
    return ReadbackReceipt(
        receipt_id=receipt_id,
        group_id=group_id,
        field_id=field_id,
        version=version,
        readback_value=value,
        observed_at=at,
        terminal_id=terminal,
    )


def cf(
    receipt_id: str,
    bound: str,
    at: int,
    principal: str | None = None,
    terminal: str = "T-B",
) -> ConfirmationReceipt:
    return ConfirmationReceipt(
        receipt_id=receipt_id,
        bound_readback_id=bound,
        # 默认按 g1 本人身份确认；g2 场景显式传 visitor-2。
        principal="visitor-1" if principal is None else principal,
        observed_at=at,
        terminal_id=terminal,
    )


class HappyPathTests(unittest.TestCase):
    def test_full_group_confirmation_is_complete(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10),
            rb("rb-id", "g1", "id_no", "X-001", 11, terminal="T-C"),
            rb("rb-addr", "g2", "address", "北京", 12, terminal="T-A"),
        ]
        confirmations = [
            cf("c-name", "rb-name", 20, principal="visitor-1"),
            cf("c-id", "rb-id", 21, principal="visitor-1", terminal="T-C"),
            cf("c-addr", "rb-addr", 22, principal="visitor-2"),
        ]
        report = verify(groups, 1, readbacks, confirmations)

        self.assertEqual(report.group("g1").missing_attestations, ())
        self.assertEqual(report.group("g2").missing_attestations, ())
        self.assertTrue(report.group("g1").is_complete)
        self.assertTrue(report.group("g2").is_complete)
        self.assertEqual(report.anomalies, ())
        for evidence in report.group("g1").evidence:
            self.assertEqual(evidence.status, EVIDENCE_CURRENT)
            self.assertTrue(evidence.has_valid_confirmation)

    def test_partial_confirmation_leaves_other_fields_missing(self) -> None:
        groups = make_groups()
        report = verify(
            groups,
            1,
            readbacks=[rb("rb-name", "g1", "name", "张三", 10)],
            confirmations=[cf("c-name", "rb-name", 20)],
        )
        g1 = report.group("g1")
        # 一次确认只确认绑定读回的那个字段，id_no 仍缺签认。
        self.assertEqual(g1.missing_attestations, ("id_no",))
        self.assertFalse(g1.is_complete)
        # 完全没有事件的 g2 两个字段…… g2 只有一个字段，整体缺失。
        self.assertEqual(report.group("g2").missing_attestations, ("address",))

    def test_multiple_readbacks_same_field_latest_valid_covers(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-old", "g1", "name", "错值", 10),
            rb("rb-new", "g1", "name", "张三", 12),
        ]
        confirmations = [
            cf("c-old", "rb-old", 11),
            cf("c-new", "rb-new", 13),
        ]
        report = verify(groups, 1, readbacks, confirmations)
        evidence_by_id = {e.receipt_id: e for e in report.group("g1").evidence}
        self.assertEqual(
            evidence_by_id["rb-old"].status, EVIDENCE_CONTENT_MISMATCH
        )
        self.assertEqual(evidence_by_id["rb-new"].status, EVIDENCE_CURRENT)
        self.assertEqual(
            evidence_by_id["rb-old"].confirmations[0].status, CONFIRMATION_VOID
        )
        self.assertEqual(
            evidence_by_id["rb-new"].confirmations[0].status, CONFIRMATION_VALID
        )
        # 任一张有效确认覆盖了 name，name 不再缺失。
        self.assertEqual(report.group("g1").missing_attestations, ("id_no",))

    def test_input_list_order_does_not_affect_result(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10),
            rb("rb-id", "g1", "id_no", "X-001", 11),
        ]
        confirmations = [
            cf("c-id", "rb-id", 21),
            cf("c-name", "rb-name", 20),
        ]
        first = verify(groups, 1, readbacks, confirmations)
        second = verify(
            groups,
            1,
            list(reversed(readbacks)),
            list(reversed(confirmations)),
        )
        self.assertEqual(
            first.group("g1").missing_attestations,
            second.group("g1").missing_attestations,
        )
        self.assertEqual(
            [e.receipt_id for e in first.group("g1").evidence],
            [e.receipt_id for e in second.group("g1").evidence],
        )

    def test_per_group_effective_versions(self) -> None:
        groups = make_groups()
        report = verify(
            groups,
            {"g1": 2, "g2": 1},
            readbacks=[
                rb("rb-name", "g1", "name", "张三", 10, version=1),
                rb("rb-addr", "g2", "address", "北京", 11, version=1),
            ],
            confirmations=[
                cf("c-name", "rb-name", 20),
                cf("c-addr", "rb-addr", 21, principal="visitor-2"),
            ],
        )
        self.assertEqual(
            report.group("g1").evidence[0].status, EVIDENCE_STALE_VERSION
        )
        self.assertEqual(report.group("g2").evidence[0].status, EVIDENCE_CURRENT)
        self.assertEqual(report.group("g1").missing_attestations, ("name", "id_no"))
        self.assertEqual(report.group("g2").missing_attestations, ())

    def test_missing_version_mapping_raises(self) -> None:
        with self.assertRaises(KeyError):
            verify(make_groups(), {"g1": 1}, readbacks=[], confirmations=[])


class CorrectionTests(unittest.TestCase):
    def test_correction_invalidates_same_group_old_confirmation(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10),
            rb("rb-id", "g1", "id_no", "X-001", 11),
        ]
        confirmations = [
            cf("c-name", "rb-name", 12),
            cf("c-id", "rb-id", 13),
        ]
        corrections = [FieldCorrection("g1", "name", "张三丰", 30, "T-C")]
        report = verify(groups, 1, readbacks, confirmations, corrections)

        g1 = report.group("g1")
        evidence = {e.receipt_id: e for e in g1.evidence}
        self.assertEqual(
            evidence["rb-name"].status, EVIDENCE_SUPERSEDED_BY_CORRECTION
        )
        self.assertEqual(
            evidence["rb-name"].confirmations[0].status, CONFIRMATION_VOID
        )
        self.assertIn(
            REASON_CORRECTION,
            evidence["rb-name"].confirmations[0].reasons,
        )
        # 同组另一个字段的确认保留。
        self.assertEqual(
            evidence["rb-id"].confirmations[0].status, CONFIRMATION_VALID
        )
        self.assertEqual(g1.missing_attestations, ("name",))
        self.assertEqual(g1.corrections[0].new_value, "张三丰")

    def test_unrelated_group_confirmation_survives_correction(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10),
            rb("rb-addr", "g2", "address", "北京", 11),
        ]
        confirmations = [
            cf("c-name", "rb-name", 12, principal="visitor-1"),
            cf("c-addr", "rb-addr", 13, principal="visitor-2"),
        ]
        corrections = [FieldCorrection("g1", "name", "张三丰", 30, "T-C")]
        report = verify(groups, 1, readbacks, confirmations, corrections)

        g2_evidence = report.group("g2").evidence[0]
        self.assertEqual(g2_evidence.status, EVIDENCE_CURRENT)
        self.assertEqual(
            g2_evidence.confirmations[0].status, CONFIRMATION_VALID
        )
        self.assertEqual(report.group("g2").missing_attestations, ())

    def test_reconfirmation_after_correction_completes_group(self) -> None:
        groups = [
            FieldGroup(
                "g1",
                [FieldSpec("name", "姓名", "张三丰")],
                principal_id="visitor-1",
            )
        ]
        readbacks = [
            rb("rb-old", "g1", "name", "张三", 10),
            rb("rb-new", "g1", "name", "张三丰", 41),
        ]
        confirmations = [
            cf("c-old", "rb-old", 12),
            cf("c-new", "rb-new", 42),
        ]
        corrections = [FieldCorrection("g1", "name", "张三丰", 40, "T-C")]
        report = verify(groups, 1, readbacks, confirmations, corrections)

        evidence = {e.receipt_id: e for e in report.group("g1").evidence}
        self.assertEqual(
            evidence["rb-old"].confirmations[0].status, CONFIRMATION_VOID
        )
        self.assertEqual(
            evidence["rb-new"].confirmations[0].status, CONFIRMATION_VALID
        )
        self.assertEqual(report.group("g1").missing_attestations, ())

    def test_correction_before_readback_does_not_supersede_it(self) -> None:
        groups = [
            FieldGroup("g1", [FieldSpec("name", "姓名", "张三丰")])
        ]
        corrections = [FieldCorrection("g1", "name", "张三丰", 5, "T-C")]
        readbacks = [rb("rb-new", "g1", "name", "张三丰", 10)]
        confirmations = [cf("c-new", "rb-new", 12)]
        report = verify(groups, 1, readbacks, confirmations, corrections)
        self.assertEqual(
            report.group("g1").evidence[0].status, EVIDENCE_CURRENT
        )
        self.assertEqual(
            report.group("g1").evidence[0].confirmations[0].status,
            CONFIRMATION_VALID,
        )


class VersionAndContentTests(unittest.TestCase):
    def test_stale_version_voids_confirmation(self) -> None:
        groups = make_groups()
        report = verify(
            groups,
            2,
            readbacks=[rb("rb-name", "g1", "name", "张三", 10, version=1)],
            confirmations=[cf("c-name", "rb-name", 12)],
        )
        evidence = report.group("g1").evidence[0]
        self.assertEqual(evidence.status, EVIDENCE_STALE_VERSION)
        self.assertEqual(evidence.confirmations[0].status, CONFIRMATION_VOID)
        self.assertIn(REASON_STALE_VERSION, evidence.confirmations[0].reasons)
        self.assertEqual(
            report.group("g1").missing_attestations, ("name", "id_no")
        )

    def test_content_mismatch_voids_confirmation(self) -> None:
        groups = make_groups()
        report = verify(
            groups,
            1,
            readbacks=[rb("rb-name", "g1", "name", "李四", 10)],
            confirmations=[cf("c-name", "rb-name", 12)],
        )
        evidence = report.group("g1").evidence[0]
        self.assertEqual(evidence.status, EVIDENCE_CONTENT_MISMATCH)
        self.assertIn(
            REASON_CONTENT_MISMATCH, evidence.confirmations[0].reasons
        )
        self.assertEqual(evidence.confirmations[0].status, CONFIRMATION_VOID)

    def test_reasons_can_accumulate(self) -> None:
        groups = make_groups()
        report = verify(
            groups,
            2,
            readbacks=[rb("rb-name", "g1", "name", "李四", 10, version=1)],
            confirmations=[cf("c-name", "rb-name", 12)],
            corrections=[FieldCorrection("g1", "name", "王五", 30, "T-C")],
        )
        reasons = report.group("g1").evidence[0].confirmations[0].reasons
        self.assertIn(REASON_CORRECTION, reasons)
        self.assertIn(REASON_STALE_VERSION, reasons)
        self.assertIn(REASON_CONTENT_MISMATCH, reasons)
        # 证据主状态取最严的"已被更正取代"。
        self.assertEqual(
            report.group("g1").evidence[0].status,
            EVIDENCE_SUPERSEDED_BY_CORRECTION,
        )


class AgentChangePolicyTests(unittest.TestCase):
    def _agent_setup(self) -> tuple[list[FieldGroup], list, list, AgentChange]:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10),
            rb("rb-addr", "g2", "address", "北京", 11),
        ]
        confirmations = [
            cf("c-name", "rb-name", 12, principal="visitor-1"),
            cf("c-addr", "rb-addr", 13, principal="visitor-2"),
        ]
        change = AgentChange(new_agent="agent-9", observed_at=30, terminal_id="T-D")
        return groups, readbacks, confirmations, change

    def test_no_reconfirmation_policy_keeps_confirmations(self) -> None:
        groups, readbacks, confirmations, change = self._agent_setup()
        report = verify(
            groups, 1, readbacks, confirmations, agent_changes=[change],
            reconfirmation_policy=NoReconfirmation(),
        )
        for group_result in report.groups.values():
            for evidence in group_result.evidence:
                self.assertEqual(
                    evidence.confirmations[0].status, CONFIRMATION_VALID
                )
            self.assertIsNone(group_result.principal_required_since)

    def test_all_groups_policy_requires_principal_after_change(self) -> None:
        groups, readbacks, confirmations, change = self._agent_setup()
        # 更换后由新代理在 g1 上确认（非本人），g2 由本人重新确认。
        post_readbacks = [
            rb("rb-name-2", "g1", "name", "张三", 40),
            rb("rb-addr-2", "g2", "address", "北京", 41),
        ]
        post_confirmations = [
            cf("c-name-2", "rb-name-2", 42, principal="agent-9"),
            cf("c-addr-2", "rb-addr-2", 43, principal="visitor-2"),
        ]
        report = verify(
            groups,
            1,
            readbacks + post_readbacks,
            confirmations + post_confirmations,
            agent_changes=[change],
            reconfirmation_policy=AllGroupsReconfirmation(),
        )
        g1 = report.group("g1")
        g2 = report.group("g2")
        self.assertEqual(g1.principal_required_since, 30)
        self.assertEqual(g2.principal_required_since, 30)

        post_g1 = g1.evidence_for("rb-name-2").confirmations[0]
        self.assertEqual(post_g1.status, CONFIRMATION_VOID)
        self.assertIn(REASON_NOT_PRINCIPAL, post_g1.reasons)

        # 本人在门槛之后重新确认即满足要求，确认有效。
        post_g2 = g2.evidence_for("rb-addr-2").confirmations[0]
        self.assertEqual(post_g2.status, CONFIRMATION_VALID)
        self.assertEqual(post_g2.reasons, ())

        # g1 的 name 在更换前已由本人确认（门槛之外，仍有效），故 name
        # 不缺签认；id_no 从未确认，仍缺失。门槛之后的代办人确认不生效。
        self.assertEqual(g1.missing_attestations, ("id_no",))
        self.assertEqual(g2.missing_attestations, ())

    def test_configured_groups_policy_only_affects_listed_groups(self) -> None:
        groups, readbacks, confirmations, change = self._agent_setup()
        # 更换后：g1 由代办人确认（应被拒），g2 由本人确认（策略未命中，
        # 即便非本人也不受门槛约束）。
        post_readbacks = [
            rb("rb-name-2", "g1", "name", "张三", 40),
            rb("rb-addr-2", "g2", "address", "北京", 41),
        ]
        post_confirmations = [
            cf("c-name-2", "rb-name-2", 42, principal="agent-9"),
            cf("c-addr-2", "rb-addr-2", 43, principal="agent-9"),
        ]
        report = verify(
            groups,
            1,
            readbacks + post_readbacks,
            confirmations + post_confirmations,
            agent_changes=[change],
            reconfirmation_policy=ConfiguredGroupsReconfirmation({"g1"}),
        )
        self.assertEqual(
            report.group("g1").principal_required_since, 30
        )
        self.assertIsNone(report.group("g2").principal_required_since)

        # g1 在名单内：门槛后代办人确认作废；更换前的本人旧确认保留。
        self.assertEqual(
            report.group("g1").evidence_for("rb-name").confirmations[0].status,
            CONFIRMATION_VALID,
        )
        self.assertEqual(
            report.group("g1").evidence_for("rb-name-2").confirmations[0].status,
            CONFIRMATION_VOID,
        )
        # g2 不在名单内：没有门槛，更换前后的确认都有效。
        self.assertEqual(
            report.group("g2").evidence_for("rb-addr").confirmations[0].status,
            CONFIRMATION_VALID,
        )
        self.assertEqual(
            report.group("g2").evidence_for("rb-addr-2").confirmations[0].status,
            CONFIRMATION_VALID,
        )

    def test_plain_function_policy_is_supported(self) -> None:
        groups, readbacks, confirmations, change = self._agent_setup()

        def policy(group_id: str, _change: AgentChange) -> bool:
            return group_id == "g2"

        report = verify(
            groups, 1, readbacks, confirmations, agent_changes=[change],
            reconfirmation_policy=CallableReconfirmationPolicy(policy),
        )
        self.assertIsNone(report.group("g1").principal_required_since)
        self.assertEqual(report.group("g2").principal_required_since, 30)

    def test_latest_agent_change_sets_threshold(self) -> None:
        groups = make_groups()
        readbacks = [rb("rb-name", "g1", "name", "张三", 10)]
        confirmations = [cf("c-name", "rb-name", 60, principal="visitor-1")]
        changes = [
            AgentChange(new_agent="a1", observed_at=20, terminal_id="T-D"),
            AgentChange(new_agent="a2", observed_at=50, terminal_id="T-D"),
        ]
        report = verify(
            groups, 1, readbacks, confirmations, agent_changes=changes,
            reconfirmation_policy=AllGroupsReconfirmation(),
        )
        # 门槛取最近一次更换；本人在门槛之后确认，满足重确认要求，有效。
        self.assertEqual(report.group("g1").principal_required_since, 50)
        status = report.group("g1").evidence[0].confirmations[0]
        self.assertEqual(status.status, CONFIRMATION_VALID)
        self.assertEqual(status.reasons, ())

    def test_confirmation_before_change_threshold_still_valid_basis(self) -> None:
        groups = make_groups()
        readbacks = [rb("rb-name", "g1", "name", "张三", 10)]
        confirmations = [cf("c-name", "rb-name", 15, principal="agent-7")]
        change = AgentChange(new_agent="agent-9", observed_at=30, terminal_id="T-D")
        report = verify(
            groups, 1, readbacks, confirmations, agent_changes=[change],
            reconfirmation_policy=AllGroupsReconfirmation(),
        )
        # 更换前的确认在门槛之外：agent_change/not_principal 不适用，
        # 但策略要求更换后重确认，因此门槛时间仍记录在组上，旧确认保留。
        status = report.group("g1").evidence[0].confirmations[0]
        self.assertEqual(status.status, CONFIRMATION_VALID)
        self.assertEqual(report.group("g1").principal_required_since, 30)


class AnomalyTests(unittest.TestCase):
    def test_orphan_confirmation_is_reported_separately(self) -> None:
        groups = make_groups()
        orphan = cf("c-orphan", "rb-missing", 20)
        report = verify(groups, 1, readbacks=[], confirmations=[orphan])
        self.assertEqual(len(report.orphan_confirmations), 1)
        self.assertEqual(
            report.orphan_confirmations[0].status, CONFIRMATION_ORPHAN
        )
        self.assertIn(
            REASON_ORPHAN_READBACK,
            report.orphan_confirmations[0].reasons,
        )
        self.assertTrue(
            any(
                anomaly.code == "confirmation_bound_readback_unknown"
                for anomaly in report.anomalies
            )
        )

    def test_duplicate_readback_and_confirmation_ids(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-dup", "g1", "name", "张三", 10),
            rb("rb-dup", "g1", "id_no", "X-001", 11),
        ]
        confirmations = [
            cf("c-dup", "rb-dup", 12),
            cf("c-dup", "rb-dup", 13),
        ]
        report = verify(groups, 1, readbacks, confirmations)
        codes = {anomaly.code for anomaly in report.anomalies}
        self.assertIn("duplicate_readback_id", codes)
        self.assertIn("duplicate_confirmation_id", codes)
        # 两张读回都保留为可复核证据；确认绑定到先到（占用 id）的那张。
        evidence = report.group("g1").evidence
        self.assertEqual(len(evidence), 2)
        bound = report.group("g1").evidence_for("rb-dup")
        self.assertEqual(bound.readback.field_id, "name")
        self.assertEqual(len(bound.confirmations), 2)

    def test_unknown_group_and_field_references(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-x", "g-unknown", "name", "张三", 10),
            rb("rb-y", "g1", "ghost", "X", 11),
        ]
        corrections = [
            FieldCorrection("g-unknown", "name", "Z", 20, "T-C"),
            FieldCorrection("g1", "ghost", "Z", 21, "T-C"),
        ]
        confirmations = [
            cf("c-x", "rb-x", 12),
            cf("c-y", "rb-y", 13),
        ]
        report = verify(
            groups, 1, readbacks, confirmations, corrections=corrections
        )
        codes = {anomaly.code for anomaly in report.anomalies}
        self.assertIn("readback_unknown_group", codes)
        self.assertIn("readback_unknown_field", codes)
        self.assertIn("correction_unknown_group", codes)
        self.assertIn("correction_unknown_field", codes)
        # 未知字段的读回留在组证据里但状态明确，确认作废。
        g1_evidence = report.group("g1").evidence
        self.assertEqual(g1_evidence[0].status, EVIDENCE_UNKNOWN_FIELD)
        self.assertEqual(
            g1_evidence[0].confirmations[0].status, CONFIRMATION_VOID
        )

    def test_verify_events_rejects_unknown_event_type(self) -> None:
        with self.assertRaises(TypeError):
            verify_events(make_groups(), 1, events=["not-an-event"])


class InterleavingTests(unittest.TestCase):
    def test_confirmation_arrives_before_its_readback_is_void(self) -> None:
        groups = make_groups()
        # 终端 B 的确认先到达，终端 A 的读回后到达（observed_at 倒置）。
        readback = rb("rb-late", "g1", "name", "张三", 30, terminal="T-A")
        early_confirmation = cf(
            "c-early", "rb-late", 20, terminal="T-B"
        )
        report = verify(groups, 1, [readback], [early_confirmation])
        status = report.group("g1").evidence[0].confirmations[0]
        self.assertEqual(status.status, CONFIRMATION_VOID)
        self.assertIn(REASON_CONFIRMATION_BEFORE_READBACK, status.reasons)
        self.assertEqual(report.group("g1").missing_attestations, ("name", "id_no"))

    def test_interleaved_terminal_lifecycle(self) -> None:
        groups = make_groups()
        events = [
            # T-A 念 g1.name；T-C 念 g2.address。
            rb("rb-name", "g1", "name", "张三", 10, terminal="T-A"),
            rb("rb-addr", "g2", "address", "北京", 11, terminal="T-C"),
            # T-B 上访客先确认 g2，再确认 g1。
            cf("c-addr", "rb-addr", 12, principal="visitor-2", terminal="T-B"),
            cf("c-name", "rb-name", 13, principal="visitor-1", terminal="T-B"),
            # T-D 代理更换，策略只要求 g1 本人重确认。
            AgentChange(new_agent="agent-9", observed_at=20, terminal_id="T-D"),
            # T-A 重新念 g1.name；T-B 上新代理先确认（非本人，应作废），
            # 随后本人重新确认（有效）。
            rb("rb-name-2", "g1", "name", "张三", 30, terminal="T-A"),
            cf("c-name-agent", "rb-name-2", 31,
               principal="agent-9", terminal="T-B"),
            cf("c-name-2", "rb-name-2", 32,
               principal="visitor-1", terminal="T-B"),
            # T-C 上 g1.id_no 首次念读并由本人确认。
            rb("rb-id", "g1", "id_no", "X-001", 40, terminal="T-C"),
            cf("c-id", "rb-id", 41, principal="visitor-1", terminal="T-C"),
        ]
        report = verify_events(
            groups,
            1,
            events,
            reconfirmation_policy=ConfiguredGroupsReconfirmation({"g1"}),
        )
        g1 = report.group("g1")
        g2 = report.group("g2")

        # 更换门槛之前的本人旧确认不受影响，仍有效。
        old_status = g1.evidence_for("rb-name").confirmations[0]
        self.assertEqual(old_status.status, CONFIRMATION_VALID)
        # 门槛之后：代办人确认作废，本人重新确认有效。
        agent_status = g1.evidence_for("rb-name-2").confirmations[0]
        self.assertEqual(agent_status.status, CONFIRMATION_VOID)
        self.assertIn(REASON_NOT_PRINCIPAL, agent_status.reasons)
        self.assertEqual(
            g1.evidence_for("rb-name-2").confirmations[1].status,
            CONFIRMATION_VALID,
        )
        self.assertEqual(
            g1.evidence_for("rb-id").confirmations[0].status,
            CONFIRMATION_VALID,
        )
        self.assertEqual(g1.missing_attestations, ())

        # g2 不在策略名单内，确认自始至终有效。
        self.assertEqual(
            g2.evidence[0].confirmations[0].status, CONFIRMATION_VALID
        )
        self.assertEqual(g2.missing_attestations, ())
        self.assertEqual(report.anomalies, ())

    def test_same_timestamp_tie_break_correction_before_readback(self) -> None:
        groups = [
            FieldGroup("g1", [FieldSpec("name", "姓名", "张三丰")])
        ]
        events = [
            rb("rb-at-5", "g1", "name", "张三丰", 5, terminal="T-A"),
            FieldCorrection("g1", "name", "张三丰", 5, "T-C"),
            cf("c-at-5", "rb-at-5", 6, terminal="T-B"),
        ]
        # 同刻按 读回 < 更正 排序：更正落在读回之后，读回被取代。
        report = verify_events(groups, 1, events)
        self.assertEqual(
            report.group("g1").evidence[0].status,
            EVIDENCE_SUPERSEDED_BY_CORRECTION,
        )
        self.assertEqual(
            report.group("g1").evidence[0].confirmations[0].status,
            CONFIRMATION_VOID,
        )

    def test_same_timestamp_tie_break_agent_change_before_confirmation(self) -> None:
        groups = make_groups()
        events = [
            rb("rb-name", "g1", "name", "张三", 10, terminal="T-A"),
            AgentChange(new_agent="agent-9", observed_at=20, terminal_id="T-D"),
            cf("c-name", "rb-name", 20, principal="visitor-1", terminal="T-B"),
        ]
        report = verify_events(
            groups, 1, events,
            reconfirmation_policy=AllGroupsReconfirmation(),
        )
        # 同刻按 代理更换 < 确认 排序：确认落在门槛之后；本人确认满足
        # 重新签认要求，仍然有效且不附带任何失效原因。
        status = report.group("g1").evidence[0].confirmations[0]
        self.assertEqual(status.status, CONFIRMATION_VALID)
        self.assertEqual(status.reasons, ())
        self.assertEqual(report.group("g1").principal_required_since, 20)

    def test_mixed_event_entry_matches_separated_entry(self) -> None:
        groups = make_groups()
        readbacks = [rb("rb-name", "g1", "name", "张三", 10)]
        confirmations = [cf("c-name", "rb-name", 12)]
        corrections = [FieldCorrection("g1", "name", "张三x", 30, "T-C")]
        separated = verify(groups, 1, readbacks, confirmations, corrections)
        mixed = verify_events(
            groups, 1, [*confirmations, *corrections, *readbacks]
        )
        self.assertEqual(
            separated.group("g1").missing_attestations,
            mixed.group("g1").missing_attestations,
        )
        self.assertEqual(
            [e.status for e in separated.group("g1").evidence],
            [e.status for e in mixed.group("g1").evidence],
        )


class PureFunctionTests(unittest.TestCase):
    def test_inputs_are_not_mutated(self) -> None:
        groups = make_groups()
        readbacks = [rb("rb-name", "g1", "name", "张三", 10)]
        confirmations = [cf("c-name", "rb-name", 12)]
        corrections = [FieldCorrection("g1", "name", "x", 30, "T-C")]
        changes = [AgentChange(new_agent="a", observed_at=40, terminal_id="T-D")]

        snapshots = (
            repr(groups), repr(readbacks), repr(confirmations),
            repr(corrections), repr(changes),
        )
        verify(
            groups, 1, readbacks, confirmations, corrections, changes,
            reconfirmation_policy=AllGroupsReconfirmation(),
        )
        self.assertEqual(
            snapshots,
            (
                repr(groups), repr(readbacks), repr(confirmations),
                repr(corrections), repr(changes),
            ),
        )

    def test_repeated_calls_are_deterministic(self) -> None:
        groups = make_groups()
        readbacks = [
            rb("rb-name", "g1", "name", "张三", 10, terminal="T-A"),
            rb("rb-addr", "g2", "address", "北京", 11, terminal="T-C"),
        ]
        confirmations = [
            cf("c-addr", "rb-addr", 12, principal="visitor-2"),
            cf("c-name", "rb-name", 13, principal="visitor-1"),
        ]
        first = verify(groups, 1, readbacks, confirmations)
        second = verify(groups, 1, readbacks, confirmations)
        self.assertEqual(repr(first), repr(second))

    def test_empty_groups_and_no_events(self) -> None:
        report = verify([], 1)
        self.assertEqual(dict(report.groups), {})
        self.assertEqual(report.orphan_confirmations, ())
        self.assertEqual(report.anomalies, ())

        groups = make_groups()
        report = verify(groups, 1)
        self.assertEqual(
            report.group("g1").missing_attestations, ("name", "id_no")
        )
        self.assertEqual(report.group("g2").missing_attestations, ("address",))
        self.assertEqual(report.group("g1").evidence, ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
