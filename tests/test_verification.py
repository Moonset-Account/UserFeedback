"""接管边界核验测试：旧证据含义固定、漂移检测、两两独立性报告。"""

from __future__ import annotations

import unittest

from witness_independence import (
    RelationshipHistory,
    WitnessTicket,
    evaluate_evidence,
    pairwise_independence_report,
)


def build_takeover_history():
    """RA9 在 [100,200) 接管 RA1；carol 的设备 D9 挂 RA9。"""
    h = RelationshipHistory()
    h.add_person_device("alice", "D1")
    h.add_person_device("carol", "D9")
    h.add_device_admin("D1", "RA1")
    h.add_device_admin("D9", "RA9")
    h.add_takeover("RA9", "RA1", start=100, end=200)
    return h


class EvidenceEvaluationTest(unittest.TestCase):
    def setUp(self):
        self.h = build_takeover_history()
        # 旧票：接管生效期间签发，域为 {RA1, RA9}。
        self.old_ticket = WitnessTicket(
            ticket_id="old", person="alice", role="guard", cost=1, issued_at=150
        )
        # 参照票：carol/RA9，在接管期间与旧票域相交。
        self.ref = WitnessTicket(
            ticket_id="ref", person="carol", role="auditor", cost=1, issued_at=150
        )

    def test_issuance_semantics_remain_fixed_after_takeover_ends(self):
        # 核验时刻在接管结束之后。
        ev = evaluate_evidence(self.h, self.old_ticket, as_of=250,
                               reference_tickets=[self.ref])
        # 独立性按签发时点（接管期间）解析 -> 两票域相交，不独立。
        self.assertFalse(ev.independent)
        # 当前视图恢复为 {RA1}，与签发视图不同 -> 漂移。
        self.assertTrue(ev.stale)
        self.assertEqual(ev.issuance_domain, frozenset({"RA1", "RA9"}))
        self.assertEqual(ev.current_domain, frozenset({"RA1"}))
        self.assertEqual(ev.issuance_device, "D1")
        notes = " ".join(ev.notes)
        self.assertIn("控制域移除", notes)
        self.assertIn("控制域相交", notes)

    def test_old_ticket_independent_when_issued_before_takeover(self):
        pre_ticket = WitnessTicket(
            ticket_id="pre", person="alice", role="guard", cost=1, issued_at=50
        )
        ev = evaluate_evidence(self.h, pre_ticket, as_of=250,
                               reference_tickets=[self.ref])
        # 接管前签发：域只有 RA1，与 RA9 不相交 -> 独立。
        self.assertTrue(ev.independent)
        # 签发视图与接管结束后的当前视图都是 {RA1} -> 未漂移。
        self.assertFalse(ev.stale)

    def test_stale_due_to_device_rebinding(self):
        # alice 的旧绑定在 t=200 结束，之后改绑 D5（新管理员 RA5）。
        h = RelationshipHistory()
        h.add_person_device("alice", "D1", end=200)
        h.add_person_device("alice", "D5", start=200)
        h.add_device_admin("D1", "RA1")
        h.add_device_admin("D5", "RA5", start=200)
        old = WitnessTicket(
            ticket_id="old", person="alice", role="guard", cost=1, issued_at=150
        )
        ev = evaluate_evidence(h, old, as_of=250)
        self.assertTrue(ev.stale)
        self.assertEqual(ev.issuance_device, "D1")
        self.assertEqual(ev.current_device, "D5")
        self.assertIn("设备视图变化", " ".join(ev.notes))

    def test_current_view_missing_marks_stale(self):
        # alice 的绑定在 t>=200 彻底失效（覆盖为有界区间）。
        h = RelationshipHistory()
        h.add_person_device("alice", "D1", end=200)
        h.add_device_admin("D1", "RA1")
        t = WitnessTicket(
            ticket_id="x", person="alice", role="guard", cost=1, issued_at=150
        )
        ev = evaluate_evidence(h, t, as_of=250)
        self.assertTrue(ev.stale)
        self.assertIsNone(ev.current_device)
        self.assertEqual(ev.current_domain, frozenset())
        # 签发语义仍可解析。
        self.assertEqual(ev.issuance_device, "D1")

    def test_shared_device_recorded_in_notes(self):
        # 两人共用设备 D1（carol 改绑到 D1，时段不重叠地录入，核验按各自时点）。
        h = RelationshipHistory()
        h.add_person_device("alice", "D1")
        h.add_person_device("carol", "D1", start=200)
        h.add_device_admin("D1", "RA1")
        t1 = WitnessTicket(
            ticket_id=1, person="alice", role="guard", cost=1, issued_at=150
        )
        t2 = WitnessTicket(
            ticket_id=2, person="carol", role="auditor", cost=1, issued_at=250
        )
        ev = evaluate_evidence(h, t1, as_of=300, reference_tickets=[t2])
        self.assertFalse(ev.independent)
        self.assertIn("共用设备", " ".join(ev.notes))


class PairwiseReportTest(unittest.TestCase):
    def test_report_lists_conflicting_pairs_by_issuance_time(self):
        h = build_takeover_history()
        # dave 的设备挂独立管理员 RA8，与接管场景完全无关。
        h.add_person_device("dave", "D8")
        h.add_device_admin("D8", "RA8")
        # 接管期间的票与 RA9 的票冲突；接管后独立人员的票不冲突。
        during = WitnessTicket(
            ticket_id=1, person="alice", role="guard", cost=1, issued_at=150
        )
        after = WitnessTicket(
            ticket_id=2, person="dave", role="guard", cost=1, issued_at=250
        )
        carol = WitnessTicket(
            ticket_id=3, person="carol", role="auditor", cost=1, issued_at=150
        )
        conflicts, notes = pairwise_independence_report(h, [during, after, carol])
        self.assertEqual(conflicts, ((1, 3),))
        self.assertIn("控制域相交", notes[0])

    def test_report_empty_when_all_independent(self):
        h = build_takeover_history()
        t1 = WitnessTicket(
            ticket_id=1, person="alice", role="guard", cost=1, issued_at=50
        )
        t2 = WitnessTicket(
            ticket_id=2, person="carol", role="auditor", cost=1, issued_at=250
        )
        conflicts, notes = pairwise_independence_report(h, [t1, t2])
        self.assertEqual(conflicts, ())
        self.assertEqual(notes, ())


if __name__ == "__main__":
    unittest.main()
