"""时序关系测试：半开区间边界、分层闭包、临时接管、交错生效与异常路径。"""

from __future__ import annotations

import unittest

from witness_independence import (
    ControlCycleError,
    Interval,
    OverlappingBindingError,
    RelationshipHistory,
    UnresolvedTicketError,
    WitnessTicket,
)


class IntervalTest(unittest.TestCase):
    def test_half_open_semantics(self):
        iv = Interval(10, 20)
        self.assertTrue(iv.contains(10))   # 左闭
        self.assertTrue(iv.contains(19))
        self.assertFalse(iv.contains(20))  # 右开
        self.assertFalse(iv.contains(9))

    def test_unbounded_interval(self):
        iv = Interval()
        self.assertTrue(iv.contains(0))
        self.assertTrue(iv.contains(10**9))

    def test_overlap_half_open(self):
        # 端点相接（a.end == b.start）不算重叠。
        self.assertFalse(Interval.overlaps(Interval(0, 10), Interval(10, 20)))
        self.assertTrue(Interval.overlaps(Interval(0, 11), Interval(10, 20)))
        self.assertTrue(Interval.overlaps(Interval(), Interval(5, 9)))
        self.assertFalse(
            Interval.overlaps(Interval(0, 5), Interval(5, None))
        )

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            Interval(10, 10)
        with self.assertRaises(ValueError):
            Interval(20, 10)


class TemporalBindingTest(unittest.TestCase):
    def test_person_device_switch_at_boundary(self):
        h = RelationshipHistory()
        h.add_person_device("alice", "D1", end=100)
        h.add_person_device("alice", "D2", start=100)
        self.assertEqual(h.device_of("alice", 99), "D1")
        self.assertEqual(h.device_of("alice", 100), "D2")  # 右开切换

    def test_missing_binding_raises(self):
        h = RelationshipHistory()
        with self.assertRaises(UnresolvedTicketError):
            h.device_of("nobody", 50)
        h.add_person_device("bob", "D2", start=10, end=20)
        with self.assertRaises(UnresolvedTicketError):
            h.device_of("bob", 20)  # 右端点已失效

    def test_overlapping_distinct_bindings_rejected(self):
        h = RelationshipHistory()
        h.add_person_device("bob", "D2", start=10, end=20)
        with self.assertRaises(OverlappingBindingError):
            h.add_person_device("bob", "D3", start=15, end=25)
        # 不重叠的后续绑定允许录入。
        h.add_person_device("bob", "D3", start=20, end=30)
        self.assertEqual(h.device_of("bob", 20), "D3")


class ControlDomainTest(unittest.TestCase):
    def setUp(self):
        # RA3 -> RA2 -> RA1 三层；RA4 独立。
        self.h = RelationshipHistory()
        self.h.add_control_edge("RA2", "RA1")
        self.h.add_control_edge("RA3", "RA2")

    def test_hierarchical_closure(self):
        self.assertEqual(self.h.control_domain("RA3", 0), frozenset({"RA1", "RA2", "RA3"}))
        self.assertEqual(self.h.control_domain("RA1", 0), frozenset({"RA1"}))

    def test_time_ranged_hierarchy(self):
        # RA4 在 t>=50 之后才并入 RA1。
        self.h.add_control_edge("RA4", "RA1", start=50)
        self.assertEqual(self.h.control_domain("RA4", 49), frozenset({"RA4"}))
        self.assertEqual(
            self.h.control_domain("RA4", 50), frozenset({"RA4", "RA1"})
        )

    def test_cycle_detected(self):
        h = RelationshipHistory()
        h.add_control_edge("RA1", "RA2")
        h.add_control_edge("RA2", "RA3")
        h.add_control_edge("RA3", "RA1")
        with self.assertRaises(ControlCycleError):
            h.control_domain("RA1", 0)

    def test_cycle_only_inside_future_interval_not_active(self):
        h = RelationshipHistory()
        h.add_control_edge("RA1", "RA2")
        # 成环边在 t>=100 才生效，t=0 时无环。
        h.add_control_edge("RA2", "RA1", start=100)
        self.assertEqual(h.control_domain("RA1", 0), frozenset({"RA1", "RA2"}))
        with self.assertRaises(ControlCycleError):
            h.control_domain("RA1", 100)


class TakeoverTest(unittest.TestCase):
    def setUp(self):
        """接管场景：

        常态：alice -> D1 -> RA1；bob -> D2 -> RA2（两者独立）。
        接管：RA9 在 [100, 200) 内接管 RA1，
              即该区间内存在临时边 RA1 -> RA9。
        """
        self.h = RelationshipHistory()
        self.h.add_person_device("alice", "D1")
        self.h.add_person_device("bob", "D2")
        self.h.add_device_admin("D1", "RA1")
        self.h.add_device_admin("D2", "RA2")
        self.h.add_takeover("RA9", "RA1", start=100, end=200)

    def test_takeover_changes_domain_only_inside_window(self):
        before = self.h.control_domain("RA1", 99)
        during = self.h.control_domain("RA1", 150)
        after = self.h.control_domain("RA1", 200)
        self.assertEqual(before, frozenset({"RA1"}))
        self.assertEqual(during, frozenset({"RA1", "RA9"}))
        self.assertEqual(after, frozenset({"RA1"}))  # 接管结束自动恢复

    def test_takeover_requires_bounded_window(self):
        h = RelationshipHistory()
        with self.assertRaises(ValueError):
            h.add_takeover("RA9", "RA1", start=100, end=None)

    def test_ticket_resolved_at_issuance_inside_takeover(self):
        t_during = WitnessTicket(
            ticket_id=1, person="alice", role="guard", cost=1, issued_at=150
        )
        t_after = WitnessTicket(
            ticket_id=2, person="alice", role="guard", cost=1, issued_at=250
        )
        _, _, domain_during = self.h.resolve_ticket(t_during)
        _, _, domain_after = self.h.resolve_ticket(t_after)
        self.assertEqual(domain_during, frozenset({"RA1", "RA9"}))
        self.assertEqual(domain_after, frozenset({"RA1"}))

    def test_interleaved_tickets_across_boundary(self):
        """交错场景：接管边界两侧各有票据，冲突结论随签发时点变化。"""
        # carol 的设备挂在 RA9 之下。
        self.h.add_person_device("carol", "D9")
        self.h.add_device_admin("D9", "RA9")

        t_before = WitnessTicket(
            ticket_id="b", person="alice", role="guard", cost=1, issued_at=50
        )
        t_during = WitnessTicket(
            ticket_id="d", person="alice", role="guard", cost=1, issued_at=150
        )
        t_carol = WitnessTicket(
            ticket_id="c", person="carol", role="auditor", cost=1, issued_at=150
        )
        # 接管前：RA1 与 RA9 域不相交。
        self.assertFalse(
            self.h.domain_of_ticket(t_before) & self.h.domain_of_ticket(t_carol)
        )
        # 接管期间：alice 的域并入 RA9，与 carol 的域相交。
        self.assertTrue(
            self.h.domain_of_ticket(t_during) & self.h.domain_of_ticket(t_carol)
        )
        # 接管后恢复独立。
        t_after = WitnessTicket(
            ticket_id="a", person="alice", role="guard", cost=1, issued_at=250
        )
        self.assertFalse(
            self.h.domain_of_ticket(t_after) & self.h.domain_of_ticket(t_carol)
        )

    def test_nested_takeover_closure(self):
        # 接管边同样参与多层闭包：RA9 之上还有 RA10 的常态分层。
        self.h.add_control_edge("RA9", "RA10")
        domain = self.h.control_domain("RA1", 150)
        self.assertEqual(domain, frozenset({"RA1", "RA9", "RA10"}))
        # 接管结束后 RA9/RA10 一并从 RA1 的域中消失。
        self.assertEqual(self.h.control_domain("RA1", 250), frozenset({"RA1"}))


if __name__ == "__main__":
    unittest.main()
