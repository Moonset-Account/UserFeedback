"""求解器测试：门槛满足、人员/设备/控制域冲突、代价与票号决胜、最大组合与阻断域。"""

from __future__ import annotations

import unittest

from witness_independence import (
    DuplicateTicketError,
    InvalidRequirementError,
    OverlappingBindingError,
    RelationshipHistory,
    WitnessSolver,
    WitnessTicket,
)


def build_history():
    """构造一张含分层控制域的关系图（整数时刻）。

    控制层级：RA2 -> RA1（RA2 归 RA1 管），RA3 独立。
    人员设备：
      alice -> D1 -> RA1
      bob   -> D2 -> RA2
      carol -> D3 -> RA3
      dave  -> D4 -> RA1（与 alice 同控制域、不同设备）
    """
    h = RelationshipHistory()
    h.add_person_device("alice", "D1")
    h.add_person_device("bob", "D2")
    h.add_person_device("carol", "D3")
    h.add_person_device("dave", "D4")
    h.add_device_admin("D1", "RA1")
    h.add_device_admin("D2", "RA2")
    h.add_device_admin("D3", "RA3")
    h.add_device_admin("D4", "RA1")
    h.add_control_edge("RA2", "RA1")
    return h


def ticket(tid, person, role, cost, issued_at=100):
    return WitnessTicket(
        ticket_id=tid, person=person, role=role, cost=cost, issued_at=issued_at
    )


class SolveBasicTest(unittest.TestCase):
    def setUp(self):
        self.history = build_history()
        self.solver = WitnessSolver(self.history)

    def test_feasible_min_cost_plan(self):
        tickets = [
            ticket(1, "alice", "guard", 5),
            ticket(2, "bob", "guard", 1),
            ticket(3, "carol", "auditor", 2),
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.ticket_ids, (2, 3))
        self.assertEqual(plan.total_cost, 3)
        self.assertEqual(plan.satisfied_roles, ("auditor", "guard"))
        self.assertEqual(plan.role_blockages, ())

    def test_person_may_hold_many_tickets_but_use_one(self):
        tickets = [
            ticket(1, "alice", "guard", 1),
            ticket(2, "alice", "auditor", 1),
            ticket(3, "carol", "auditor", 1),
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertTrue(plan.feasible)
        # alice 的两张票只能选一张，auditor 必须由 carol 承担。
        self.assertEqual(plan.ticket_ids, (1, 3))

    def test_shared_device_conflict(self):
        # erin 与 alice 在不同时间段绑定同一台设备 D1。
        self.history.add_person_device("erin", "D1", start=200, end=400)
        tickets = [
            ticket(1, "alice", "guard", 1, issued_at=100),
            ticket(2, "erin", "auditor", 1, issued_at=300),
            ticket(3, "carol", "auditor", 1, issued_at=300),
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertTrue(plan.feasible)
        # erin 的票与 alice 共用 D1，auditor 只能选 carol。
        self.assertEqual(plan.ticket_ids, (1, 3))

    def test_hierarchical_domain_conflict(self):
        # bob(D2/RA2) 的控制域含 RA1，与 dave(D4/RA1) 相交，设备不同也不行。
        tickets = [
            ticket(1, "bob", "guard", 1),
            ticket(2, "dave", "auditor", 1),
            ticket(3, "carol", "auditor", 1),
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.ticket_ids, (1, 3))

    def test_role_quota_multiple_slots(self):
        # 三个互相独立的人员/设备/控制域。
        tickets = [
            ticket(1, "alice", "guard", 1),   # D1 / RA1
            ticket(2, "carol", "guard", 1),   # D3 / RA3
            ticket(3, "erin", "guard", 1),    # D5 / RA5
        ]
        self.history.add_person_device("erin", "D5")
        self.history.add_device_admin("D5", "RA5")
        plan = self.solver.solve(tickets, {"guard": 3})
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.ticket_ids, (1, 2, 3))

        # 只有两个独立人员/域时，3 席位不可行：岗位门槛不可部分满足，
        # 最大可满足岗位组合为空组合，但阻断分析仍保留该岗位与候选票。
        plan2 = self.solver.solve(tickets[:2], {"guard": 3})
        self.assertFalse(plan2.feasible)
        self.assertEqual(plan2.satisfied_roles, ())
        self.assertEqual(plan2.selected, ())
        self.assertEqual(len(plan2.role_blockages), 3)  # 每个缺额席位一份
        self.assertEqual(plan2.role_blockages[0].role, "guard")
        self.assertEqual(
            plan2.role_blockages[0].candidate_ticket_ids, (1, 2)
        )

    def test_max_combination_picks_partial_role_set(self):
        # guard 可满足；auditor 的两张票都与已占域冲突，整体不可行。
        tickets = [
            ticket(1, "alice", "guard", 1),       # D1 / {RA1}
            ticket(2, "dave", "auditor", 1),      # D4 / {RA1}
            ticket(3, "bob", "auditor", 1),       # D2 / {RA2,RA1}
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertFalse(plan.feasible)
        self.assertEqual(plan.satisfied_roles, ("guard",))
        self.assertEqual(plan.ticket_ids, (1,))
        # 同规模组合只有一个，阻断域并集记录 RA1。
        self.assertEqual(plan.blocking_domains, ("RA1",))

    def test_tie_break_by_ticket_id(self):
        tickets = [
            ticket(9, "alice", "guard", 5),
            ticket(7, "bob", "guard", 5),
            ticket(3, "carol", "guard", 5),
        ]
        plan = self.solver.solve(tickets, {"guard": 1})
        self.assertTrue(plan.feasible)
        # 同价取最小票号；注意 carol 的票号最小。
        self.assertEqual(plan.ticket_ids, (3,))

        # 多票方案同价时按排序后票号元组的字典序决胜。
        tickets2 = [
            ticket(1, "alice", "guard", 1),
            ticket(4, "bob", "auditor", 1),
            ticket(2, "carol", "auditor", 1),
        ]
        plan2 = self.solver.solve(tickets2, {"guard": 1, "auditor": 1})
        self.assertEqual(plan2.ticket_ids, (1, 2))

    def test_infeasible_reports_max_combination_and_blocking_domains(self):
        tickets = [
            ticket(1, "alice", "guard", 1),       # D1, 域 {RA1}
            ticket(2, "dave", "auditor", 1),      # D4, 域 {RA1} -> 域冲突
            ticket(3, "bob", "auditor", 1),       # D2, 域 {RA2,RA1} -> 域冲突
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertFalse(plan.feasible)
        # 最大可满足组合：guard 单独满足。
        self.assertEqual(plan.satisfied_roles, ("guard",))
        self.assertEqual(plan.ticket_ids, (1,))
        blockage = plan.role_blockages[0]
        self.assertEqual(blockage.role, "auditor")
        self.assertEqual(blockage.candidate_ticket_ids, (2, 3))
        # 阻断控制域并集含 RA1（两张 auditor 候选都撞上已占用的 RA1 域）。
        self.assertIn("RA1", plan.blocking_domains)
        reasons = " ".join(b.reason for b in blockage.blockers)
        self.assertIn("控制域相交", reasons)

    def test_blocking_includes_shared_device(self):
        # 第二岗位只有 erin 可选，而 erin 与已选 alice 共用 D1。
        self.history.add_person_device("erin", "D1", start=200, end=400)
        tickets = [
            ticket(1, "alice", "guard", 1, issued_at=100),
            ticket(2, "erin", "auditor", 1, issued_at=300),
        ]
        plan = self.solver.solve(tickets, {"guard": 1, "auditor": 1})
        self.assertFalse(plan.feasible)
        self.assertEqual(plan.satisfied_roles, ("guard",))
        blocker = plan.role_blockages[0].blockers[0]
        self.assertEqual(blocker.shared_device, "D1")
        self.assertIn("共用设备", blocker.reason)

    def test_validation_errors(self):
        with self.assertRaises(DuplicateTicketError):
            self.solver.solve(
                [ticket(1, "alice", "guard", 1), ticket(1, "bob", "guard", 1)],
                {"guard": 1},
            )
        with self.assertRaises(InvalidRequirementError):
            self.solver.solve(
                [ticket(1, "alice", "guard", 1)], {"guard": -1}
            )
        with self.assertRaises(ValueError):
            WitnessTicket(
                ticket_id=9, person="x", role="r", cost=-1, issued_at=1
            )

    def test_overlapping_binding_rejected(self):
        with self.assertRaises(OverlappingBindingError):
            self.history.add_person_device("alice", "D9", start=50, end=150)

    def test_empty_requirements(self):
        plan = self.solver.solve(
            [ticket(1, "alice", "guard", 1)], {}
        )
        self.assertTrue(plan.feasible)
        self.assertEqual(plan.selected, ())
        self.assertEqual(plan.total_cost, 0)
        self.assertEqual(plan.satisfied_roles, ())


if __name__ == "__main__":
    unittest.main()
