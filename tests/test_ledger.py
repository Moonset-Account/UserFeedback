"""CredentialLedger 端到端工作流测试：合成数据覆盖题面全部规则与交错情况。"""

import unittest

from signoff.ledger import CredentialLedger, diff_changed_ranges, clause_is_affected
from signoff.model import (
    CharRange,
    Clause,
    LedgerError,
    Occlusion,
    ParagraphVersion,
    Session,
    VisibilityReport,
)
from signoff.replay import replay_fragment


def span(text: str, piece: str) -> tuple[int, int]:
    i = text.index(piece)
    return i, i + len(piece)


def make_ledger(text: str, clauses: list[tuple[str, str, float]],
                gap_tolerance: float = 0.0) -> tuple[CredentialLedger, dict[str, tuple[int, int]]]:
    """clauses: [(clause_id, clause_text, required_seconds), ...]；段落固定 p1@v1。"""
    ledger = CredentialLedger(gap_tolerance=gap_tolerance)
    ledger.register_paragraph(ParagraphVersion("p1", "v1", text))
    ledger.register_session(Session("s-phone", "phone-1"))
    ledger.register_session(Session("s-kiosk", "kiosk-1"))
    spans: dict[str, tuple[int, int]] = {}
    for cid, ctext, required in clauses:
        s, e = span(text, ctext)
        spans[cid] = (s, e)
        ledger.register_clause(Clause(cid, "p1", "v1", s, e, required))
    return ledger, spans


def full_obs(oid: str, sid: str, t0: float, t1: float, s: int, e: int,
             ver: str = "v1") -> VisibilityReport:
    return VisibilityReport(oid, sid, t0, t1, [CharRange("p1", ver, s, e)])


class NormalScenarioTests(unittest.TestCase):
    def test_single_device_full_read_issues_credential(self) -> None:
        clause_text = "关键条款一：本人已阅读并理解全部责任与义务。"
        text = "标题\n" + clause_text + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", clause_text, 2.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("o1", "s-phone", 0, 5, s, e))

        report = ledger.build_signing_report(confirmed_at=10.0)
        self.assertTrue(report.all_satisfied)
        self.assertEqual(len(report.credentials), 1)
        cred = report.credentials[0]
        self.assertEqual(cred.clause_id, "c1")
        self.assertEqual(cred.session_id, "s-phone")
        self.assertEqual(cred.device_id, "phone-1")
        self.assertAlmostEqual(cred.dwell_seconds, 5.0)
        self.assertEqual(cred.provenance, "direct")
        self.assertEqual(report.missing, [])
        cr = report.clauses[0]
        self.assertTrue(cr.satisfied)
        self.assertEqual(cr.reason, "read_within_authenticated_session")
        # 报告自带可重放的合格片段，且单片段重放通过
        qual = [f for f in report.fragments if f.kind == "qualifying"]
        self.assertEqual(len(qual), 1)
        result = replay_fragment(qual[0])
        self.assertTrue(result["ok"], result)

    def test_duration_boundary_at_ledger_level(self) -> None:
        clause_text = "边界条款：连续可见时长必须达到规定秒数。"
        text = "标题\n" + clause_text + "\n结尾"
        for duration, required, ok in ((3.0, 3.0, True), (2.5, 3.0, False)):
            with self.subTest(duration=duration):
                ledger, sp = make_ledger(text, [("c1", clause_text, required)])
                s, e = sp["c1"]
                ledger.add_observation(full_obs("o1", "s-phone", 0, duration, s, e))
                report = ledger.build_signing_report()
                self.assertEqual(report.all_satisfied, ok)
                if not ok:
                    m = report.missing[0]
                    self.assertEqual(m.reason, "insufficient_duration")
                    self.assertAlmostEqual(m.shortfall_seconds, required - duration)

    def test_scroll_overlap_chain_credential_keeps_both_observations(self) -> None:
        ctext = "长条款：" + "字" * 96  # 长度 100
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 4.0)])
        s, e = sp["c1"]  # e - s == 100
        ledger.add_observation(full_obs("o-scroll-1", "s-phone", 0, 3, s, s + 60))
        ledger.add_observation(full_obs("o-scroll-2", "s-phone", 3, 7, s + 40, e))
        report = ledger.build_signing_report()
        self.assertTrue(report.all_satisfied)
        cred = report.credentials[0]
        self.assertEqual(set(cred.observation_ids), {"o-scroll-1", "o-scroll-2"})
        self.assertAlmostEqual(cred.dwell_seconds, 7.0)


class DeviceAndInterleavingTests(unittest.TestCase):
    def test_switch_device_does_not_concatenate_dwell(self) -> None:
        ctext = "整屏条款：两台设备各停留六秒但都不足十秒。"
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 10.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("p1", "s-phone", 0, 6, s, e))
        ledger.add_observation(full_obs("k1", "s-kiosk", 100, 106, s, e))

        report = ledger.build_signing_report(confirmed_at=200.0)
        self.assertFalse(report.all_satisfied)
        self.assertEqual(report.credentials, [])
        m = report.missing[0]
        self.assertEqual(m.reason, "insufficient_duration")
        self.assertAlmostEqual(m.best_single_session_dwell, 6.0)
        self.assertAlmostEqual(m.shortfall_seconds, 4.0)
        self.assertEqual({eff["session_id"] for eff in m.session_efforts},
                         {"s-phone", "s-kiosk"})
        self.assertTrue(all(eff["best_full_cover"] for eff in m.session_efforts))

    def test_completed_clause_inherited_in_summary_after_device_switch(self) -> None:
        ctext = "已完成条款：手机端读满规定时长后凭据入库，自助屏稍后只读片段。"
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 10.0)])
        s, e = sp["c1"]
        # 手机端：两段不连续曝光，其中 [20,30] 整段停留 10 秒达标
        ledger.add_observation(full_obs("p-a", "s-phone", 0, 6, s, e))
        ledger.add_observation(full_obs("p-done", "s-phone", 20, 30, s, e))
        # 自助屏：同一条款只看了 3 秒（不得与手机拼接）
        ledger.add_observation(full_obs("k-partial", "s-kiosk", 100, 103, s, e))

        report = ledger.build_signing_report(confirmed_at=200.0)
        self.assertTrue(report.all_satisfied)
        self.assertEqual(len(report.credentials), 1)
        self.assertEqual(report.credentials[0].session_id, "s-phone")
        self.assertEqual(report.clauses[0].reason, "read_within_authenticated_session")
        # 自助屏的努力值仍出现在缺读/评估证据中（这里条款已满足，评估挂在 clause report 上）
        eval_sessions = {se.session_id: se for se in report.clauses[0].evaluation.sessions}
        self.assertAlmostEqual(eval_sessions["s-kiosk"].best_dwell_seconds, 3.0)

    def test_interleaved_cross_device_overlap_is_split(self) -> None:
        # 题面要求的交错场景：两端时间/字符窗口互相重叠，跨端拼接会假达标。
        ctext = "交" * 100
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 2.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("p1", "s-phone", 0, 2, s, s + 60))
        ledger.add_observation(full_obs("k1", "s-kiosk", 1, 3, s + 40, e))

        report = ledger.build_signing_report()
        self.assertFalse(report.all_satisfied)
        m = report.missing[0]
        self.assertEqual(m.reason, "device_switch_split")
        self.assertEqual(m.never_visible_ranges, [])
        self.assertEqual(len(m.session_efforts), 2)
        self.assertTrue(all(not eff["best_full_cover"] for eff in m.session_efforts))
        self.assertEqual(report.credentials, [])

    def test_same_session_interleaved_overlap_continues(self) -> None:
        ctext = "续" * 100
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 4.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("o1", "s-phone", 0, 5, s, s + 60))
        ledger.add_observation(full_obs("o2", "s-phone", 4, 9, s + 40, e))
        report = ledger.build_signing_report()
        self.assertTrue(report.all_satisfied)
        self.assertAlmostEqual(report.credentials[0].dwell_seconds, 9.0)


class OcclusionAndMissingTests(unittest.TestCase):
    def test_occlusion_breaks_continuity_and_reports_shortfall(self) -> None:
        ctext = "遮挡条款：中间被弹窗覆盖两秒以上，连续时长被切断。"
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 5.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("o1", "s-phone", 0, 10, s, e))
        ledger.add_occlusion(Occlusion("oc1", 3.0, 7.0, session_id="s-phone",
                                       reason="合成弹窗"))
        report = ledger.build_signing_report()
        self.assertFalse(report.all_satisfied)
        m = report.missing[0]
        self.assertEqual(m.reason, "insufficient_duration")
        self.assertAlmostEqual(m.shortfall_seconds, 2.0)
        best = m.session_efforts[0]
        self.assertAlmostEqual(best["best_dwell_seconds"], 3.0)
        self.assertEqual(len(best["episodes"]), 2)
        # 两个被遮挡切开的片段都作为 effort 片段可重放
        effort_frags = [f for f in report.fragments if f.kind == "effort"]
        self.assertEqual(len(effort_frags), 2)
        for f in effort_frags:
            self.assertTrue(replay_fragment(f)["ok"])

    def test_missing_char_ranges_are_actionable(self) -> None:
        ctext = "缺读区间条款：" + "甲" * 88  # 100 字
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 1.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("o1", "s-phone", 0, 10, s, s + 70))
        report = ledger.build_signing_report()
        self.assertFalse(report.all_satisfied)
        m = report.missing[0]
        self.assertEqual(m.reason, "broken_continuity")
        self.assertEqual(m.never_visible_ranges, [[s + 70, e]])

    def test_no_observation_and_unauthenticated_reasons(self) -> None:
        ctext = "无人阅读条款。"
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 1.0)])
        report = ledger.build_signing_report()
        self.assertEqual(report.missing[0].reason, "no_observation")

        ledger2, sp2 = make_ledger(text, [("c1", ctext, 1.0)])
        ledger2.register_session(Session("s-bad", "device-x", authenticated=False))
        s, e = sp2["c1"]
        ledger2.add_observation(full_obs("o-bad", "s-bad", 0, 100, s, e))
        report2 = ledger2.build_signing_report()
        self.assertEqual(report2.missing[0].reason, "unauthenticated_only")
        self.assertEqual(report2.credentials, [])


class ConfirmationCutoffTests(unittest.TestCase):
    def test_confirmation_time_is_cutoff(self) -> None:
        ctext = "确认时间条款：证据不得晚于本人确认时间计入。"
        text = "标题\n" + ctext + "\n结尾"
        ledger, sp = make_ledger(text, [("c1", ctext, 5.0)])
        s, e = sp["c1"]
        ledger.add_observation(full_obs("o1", "s-phone", 0, 10, s, e))

        early = ledger.build_signing_report(confirmed_at=4.0)
        self.assertFalse(early.all_satisfied)
        self.assertEqual(early.missing[0].reason, "insufficient_duration")

        boundary = ledger.build_signing_report(confirmed_at=5.0)
        self.assertTrue(boundary.all_satisfied)

        # 也支持先记录确认时间再出报告
        ledger.confirm(5.0)
        via_confirm = ledger.build_signing_report()
        self.assertTrue(via_confirm.all_satisfied)


class RevisionTests(unittest.TestCase):
    A_TEXT = "条款A：授权平台处理签认日志，范围限于阅读时长、设备标识与可见区间。"
    D_OLD = "条款D：生效时间与服务费用以页面公示为准，调价提前七日公告。"
    D_NEW = "条款D：生效时间与服务费用以页面公示为准，调价提前十五日公告并经本人再次确认。"

    def _build_revision_ledger(self) -> tuple[CredentialLedger, dict[str, tuple[int, int]], str, str]:
        text_v1 = "文书标题\n" + self.A_TEXT + "\n中间无关段落。\n" + self.D_OLD + "\n结尾\n"
        ledger, sp = make_ledger(
            text_v1,
            [("cA", self.A_TEXT, 2.0), ("cD", self.D_OLD, 2.0)],
        )
        a0, a1 = sp["cA"]
        d0, d1 = sp["cD"]
        ledger.add_observation(full_obs("obs-a", "s-phone", 0, 4, a0, a1))
        ledger.add_observation(full_obs("obs-d", "s-phone", 10, 14, d0, d1))
        ledger.reconcile()  # 修订前签发凭据
        text_v2 = text_v1.replace("调价提前七日公告", "调价提前十五日公告并经本人再次确认", 1)
        return ledger, sp, text_v1, text_v2

    def test_diff_detects_only_changed_span(self) -> None:
        old = "abc条款D调价提前七日公告xyz"
        new = "abc条款D调价提前十五日公告并再次确认xyz"
        changed = diff_changed_ranges(old, new)
        d_start = old.index("调价")
        self.assertTrue(any(s <= d_start < e or s == e for s, e in changed))
        self.assertFalse(clause_is_affected(Clause("x", "p", "v", 0, old.index("条款D"), 1), changed))

    def test_revision_voids_only_affected_credentials(self) -> None:
        ledger, sp, _v1, text_v2 = self._build_revision_ledger()
        a0, a1 = sp["cA"]
        d0, d1 = sp["cD"]
        cred_a = next(c for c in ledger.credentials.values() if c.clause_id == "cA")
        cred_d = next(c for c in ledger.credentials.values() if c.clause_id == "cD")
        self.assertEqual(cred_a.status, "valid")
        self.assertEqual(cred_d.status, "valid")

        result = ledger.revise_paragraph("p1", "v2", text_v2)
        self.assertEqual(result.affected_clause_ids, ["cD"])
        self.assertEqual(result.unaffected_clause_ids, ["cA"])
        self.assertIn(cred_d.credential_id, result.voided_credential_ids)
        self.assertEqual(ledger.credentials[cred_d.credential_id].status, "voided")
        self.assertIsNotNone(ledger.credentials[cred_d.credential_id].status_note)
        self.assertEqual(ledger.credentials[cred_a.credential_id].status, "valid")
        # 改动区间确实落在 D 条款内部、A 条款之外
        self.assertTrue(clause_is_affected(
            Clause("cD", "p1", "v1", d0, d1, 2.0), result.changed_ranges_old))
        self.assertFalse(clause_is_affected(
            Clause("cA", "p1", "v1", a0, a1, 2.0), result.changed_ranges_old))

        # 以 v2 重新登记当前条款
        a0v2, a1v2 = span(text_v2, self.A_TEXT)
        d0v2, d1v2 = span(text_v2, self.D_NEW)
        self.assertEqual((a0v2, a1v2), (a0, a1))  # D 在 A 之后，A 坐标未平移
        inherited_a = ledger.register_clause(
            Clause("cA", "p1", "v2", a0v2, a1v2, 2.0))
        self.assertEqual(len(inherited_a), 1)
        self.assertEqual(inherited_a[0].provenance, "inherited")
        self.assertEqual(inherited_a[0].inherited_from, cred_a.credential_id)
        inherited_d = ledger.register_clause(
            Clause("cD", "p1", "v2", d0v2, d1v2, 2.0))
        self.assertEqual(inherited_d, [])  # 已作废凭据不得继承

        report = ledger.build_signing_report()
        self.assertFalse(report.all_satisfied)
        by_id = {cr.clause.clause_id: cr for cr in report.clauses}
        self.assertTrue(by_id["cA"].satisfied)
        self.assertEqual(by_id["cA"].reason, "inherited_completed_clause")
        self.assertFalse(by_id["cD"].satisfied)
        self.assertEqual(by_id["cD"].reason, "voided_by_revision")
        missing_d = next(m for m in report.missing if m.clause_id == "cD")
        self.assertTrue(missing_d.revision_voided)
        # 被作废的 D 原始合格轨道仍作为 voided_qualifying 片段保留可审计重放
        voided_frags = [f for f in report.fragments if f.kind == "voided_qualifying"]
        self.assertTrue(any(f.clause.clause_id == "cD" for f in voided_frags))
        for f in voided_frags:
            self.assertTrue(replay_fragment(f)["ok"])

    def test_unaffected_clause_with_offset_shift_inherits(self) -> None:
        a_text = "平移条款：修订发生在本文之前，条款文本逐字未变。"
        text_v1 = "原有开头\n" + a_text + "\n结尾\n"
        ledger, sp = make_ledger(text_v1, [("cA", a_text, 2.0)])
        s, e = sp["cA"]
        ledger.add_observation(full_obs("o-a", "s-phone", 0, 4, s, e))
        ledger.reconcile()
        cred_old = next(iter(ledger.credentials.values()))

        prefix = "修订新增的前言段落，包含一些改动文字。\n"
        text_v2 = prefix + text_v1
        result = ledger.revise_paragraph("p1", "v2", text_v2)
        self.assertEqual(result.affected_clause_ids, [])
        self.assertEqual(result.unaffected_clause_ids, ["cA"])
        self.assertEqual(ledger.credentials[cred_old.credential_id].status, "valid")

        s2, e2 = span(text_v2, a_text)
        self.assertNotEqual((s2, e2), (s, e))  # 偏移因前置插入而平移
        inherited = ledger.register_clause(Clause("cA", "p1", "v2", s2, e2, 2.0))
        self.assertEqual(len(inherited), 1)
        report = ledger.build_signing_report()
        self.assertTrue(report.all_satisfied)
        self.assertEqual(report.credentials[0].provenance, "inherited")
        self.assertEqual(report.credentials[0].inherited_from, cred_old.credential_id)


class ValidationTests(unittest.TestCase):
    def test_unknown_session_and_duplicate_ids_raise(self) -> None:
        ledger = CredentialLedger()
        ledger.register_paragraph(ParagraphVersion("p1", "v1", "文本内容"))
        with self.assertRaises(LedgerError):
            ledger.add_observation(VisibilityReport(
                "o1", "ghost", 0, 1, [CharRange("p1", "v1", 0, 4)]))
        ledger.register_session(Session("s1", "d1"))
        ledger.add_observation(VisibilityReport(
            "o1", "s1", 0, 1, [CharRange("p1", "v1", 0, 4)]))
        with self.assertRaises(LedgerError):
            ledger.add_observation(VisibilityReport(
                "o1", "s1", 1, 2, [CharRange("p1", "v1", 0, 4)]))

    def test_clause_out_of_text_bounds_raises(self) -> None:
        ledger = CredentialLedger()
        ledger.register_paragraph(ParagraphVersion("p1", "v1", "短文本"))
        with self.assertRaises(LedgerError):
            ledger.register_clause(Clause("c1", "p1", "v1", 0, 99, 1.0))

    def test_bad_intervals_raise_at_construction(self) -> None:
        with self.assertRaises(LedgerError):
            CharRange("p", "v", 5, 5)
        with self.assertRaises(LedgerError):
            Clause("c", "p", "v", 1, 2, 0)
        with self.assertRaises(LedgerError):
            VisibilityReport("o", "s", 5, 1, [])


if __name__ == "__main__":
    unittest.main()
