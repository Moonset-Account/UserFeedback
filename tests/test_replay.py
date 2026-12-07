"""重放与序列化测试：操作日志 JSON 往返、报告摘要一致、片段指纹防篡改。"""

import json
import unittest

from signoff.ledger import CredentialLedger
from signoff.model import (
    CharRange,
    Clause,
    LedgerError,
    Occlusion,
    ParagraphVersion,
    ReplayBundle,
    Session,
    SigningReport,
    VisibilityReport,
    to_plain,
)
from signoff.replay import replay_bundle, replay_fragment


def build_rich_ledger() -> CredentialLedger:
    """构造一个含滚动接续、遮挡打断、设备分流与修订继承的丰富账本。"""
    a_text = "长条款甲：" + "阅" * 94  # 100 字
    b_text = "条款乙：手机读完后修订，改动落在乙内部。"
    text_v1 = "标题\n" + a_text + "\n" + b_text + "\n结尾\n"
    ledger = CredentialLedger()
    ledger.register_paragraph(ParagraphVersion("p1", "v1", text_v1))
    ledger.register_session(Session("phone", "phone-1"))
    ledger.register_session(Session("kiosk", "kiosk-1"))

    a0 = text_v1.index(a_text)
    a1 = a0 + len(a_text)
    b0 = text_v1.index(b_text)
    b1 = b0 + len(b_text)
    ledger.register_clause(Clause("cA", "p1", "v1", a0, a1, 4.0))
    ledger.register_clause(Clause("cB", "p1", "v1", b0, b1, 2.0))

    # A：手机滚动重叠接续达标
    ledger.add_observation(VisibilityReport(
        "a1", "phone", 0, 3, [CharRange("p1", "v1", a0, a0 + 60)]))
    ledger.add_observation(VisibilityReport(
        "a2", "phone", 3, 7, [CharRange("p1", "v1", a0 + 40, a1)]))
    # B：手机整段读完
    ledger.add_observation(VisibilityReport(
        "b1", "phone", 10, 14, [CharRange("p1", "v1", b0, b1)]))
    # 另有一次跨设备交错的 A 片段（不影响手机轨道，只产生 effort 证据）
    ledger.add_observation(VisibilityReport(
        "a-k", "kiosk", 50, 52, [CharRange("p1", "v1", a0, a0 + 30)]))
    ledger.reconcile(confirmed_at=100.0)

    # 修订 B 内部文字 -> B 凭据作废；A 不受影响并在重新绑定后继承
    b_new = "条款乙：手机读完后修订，改动落在乙内部且文字已变化。"
    text_v2 = text_v1.replace(b_text, b_new, 1)
    result = ledger.revise_paragraph("p1", "v2", text_v2)
    assert result.affected_clause_ids == ["cB"]
    a0v2 = text_v2.index(a_text)
    a1v2 = a0v2 + len(a_text)
    b0v2 = text_v2.index(b_new)
    b1v2 = b0v2 + len(b_new)
    ledger.register_clause(Clause("cA", "p1", "v2", a0v2, a1v2, 4.0))
    ledger.register_clause(Clause("cB", "p1", "v2", b0v2, b1v2, 2.0))
    return ledger


CORE_KEYS = (
    "confirmed_at",
    "all_satisfied",
    "report_digest",
    "credentials",
    "clauses",
    "missing",
    "fragments",
)


def core(report: SigningReport) -> dict:
    d = report.to_dict()
    return {k: d[k] for k in CORE_KEYS}


class BundleReplayTests(unittest.TestCase):
    def test_ops_json_roundtrip_reproduces_report(self) -> None:
        ledger = build_rich_ledger()
        report = ledger.build_signing_report(confirmed_at=100.0)
        self.assertFalse(report.all_satisfied)  # cB 修订后缺读
        self.assertTrue(any(cr.clause.clause_id == "cA" and cr.satisfied
                           for cr in report.clauses))

        # 操作日志可 JSON 序列化（含中文）
        ops_json = json.dumps(ledger.export_ops(), ensure_ascii=False)
        ops = json.loads(ops_json)

        rebuilt = CredentialLedger.from_ops(ops)
        replayed = rebuilt.build_signing_report(confirmed_at=100.0)

        self.assertEqual(replayed.report_digest, report.report_digest)
        self.assertEqual(core(replayed), core(report))

    def test_replay_bundle_from_report_bundle(self) -> None:
        ledger = build_rich_ledger()
        report = ledger.build_signing_report(confirmed_at=100.0)

        # ReplayBundle -> JSON -> 对象 -> replay_bundle
        bundle_json = report.bundle.to_json()
        bundle = ReplayBundle.from_json(bundle_json)
        replayed = replay_bundle(bundle)
        self.assertEqual(replayed.report_digest, report.report_digest)
        self.assertEqual(core(replayed), core(report))

        # 直接传 dict / 字符串也支持
        replayed_dict = replay_bundle(report.bundle.to_dict())
        self.assertEqual(replayed_dict.report_digest, report.report_digest)
        replayed_str = replay_bundle(report.bundle.to_json())
        self.assertEqual(replayed_str.report_digest, report.report_digest)

    def test_replayed_bundle_credentials_match_lineage(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        replayed = replay_bundle(report.bundle)
        a_creds = [c for c in replayed.credentials if c.clause_id == "cA"]
        self.assertEqual(len(a_creds), 1)
        self.assertEqual(a_creds[0].provenance, "inherited")
        self.assertEqual(a_creds[0].dwell_seconds, 7.0)
        # B 在当前 v2 绑定下无有效凭据
        self.assertEqual([c for c in replayed.credentials if c.clause_id == "cB"], [])
        reasons = {m.clause_id: m.reason for m in replayed.missing}
        self.assertEqual(reasons["cB"], "voided_by_revision")


class FragmentReplayTests(unittest.TestCase):
    def test_every_report_fragment_replays(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        self.assertGreaterEqual(len(report.fragments), 3)
        for frag in report.fragments:
            with self.subTest(fragment=frag.fragment_id, kind=frag.kind):
                result = replay_fragment(frag)
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["fingerprint_match"])

    def test_tampered_fragment_fingerprint_rejected(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        frag = next(f for f in report.fragments if f.kind == "qualifying")
        data = frag.to_dict()
        # 篡改期望停留时长但保留旧指纹
        data["expected_episode"]["dwell_seconds"] = 999.0
        with self.assertRaises(LedgerError):
            replay_fragment(data)

    def test_tampered_observation_detected(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        frag = next(f for f in report.fragments if f.kind == "qualifying")
        data = frag.to_dict()
        data["observations"][0]["end"] = data["observations"][0]["end"] + 100
        with self.assertRaises(LedgerError):
            replay_fragment(data)

    def test_fragment_dict_roundtrip(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        frag = report.fragments[0]
        again = type(frag).from_dict(json.loads(json.dumps(to_plain(frag.to_dict()))))
        self.assertEqual(again.fingerprint, frag.fingerprint)
        self.assertTrue(replay_fragment(again)["ok"])


class ReportJsonTests(unittest.TestCase):
    def test_report_json_contains_required_sections(self) -> None:
        report = build_rich_ledger().build_signing_report(confirmed_at=100.0)
        text = report.to_json()
        parsed = json.loads(text)
        for key in ("all_satisfied", "credentials", "clauses", "missing",
                    "fragments", "bundle", "report_digest"):
            self.assertIn(key, parsed)
        self.assertTrue(parsed["bundle"]["ops"])
        # 中文不被转义为 \uXXXX（可读性与审计友好）
        self.assertIn("条款甲", text)


if __name__ == "__main__":
    unittest.main()
