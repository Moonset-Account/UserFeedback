"""并列裁决：先总字节，再包数，再按编号定序（两种规范键）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from broadcast_planner import BroadcastProblem, TerminalSpec, VersionSpec, plan_broadcast


def _three_terminal_tie_problem(mode: str) -> BroadcastProblem:
    # 单版本：H=0, slot=10, tiers=[20,100]
    #   1 人 need10 -> 20；2 人 need20 -> 20（恰好档）；3 人 need30 -> 100
    # 于是：1 包=100；任意 2 包（大小 1+2）=20+20=40；3 包=60。
    # 最优成本 40 且包数 2，三个 1+2 划分全部并列，由编号序裁决。
    return BroadcastProblem(
        terminals=[TerminalSpec(1, ["v"]), TerminalSpec(2, ["v"]), TerminalSpec(3, ["v"])],
        versions={"v": VersionSpec("v", 0, 10, (20, 100), max_slots=8)},
        tie_break=mode,
    )


class TestTieBreak(unittest.TestCase):
    def test_fewer_packets_wins_when_bytes_equal(self):
        # H=80, slot=40, tiers=[128,256]
        # 单台 need120 -> 128；两台 need160 -> 256
        # 合包：256 / 1 包；分包：128+128=256 / 2 包 -> 合包胜
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"]), TerminalSpec(2, ["v"])],
            versions={"v": VersionSpec("v", 80, 40, (128, 256), max_slots=8)},
        )
        plan = plan_broadcast(p)
        self.assertEqual((plan.total_bytes, plan.packet_count), (256, 1))
        self.assertEqual(plan.packets[0].members, (1, 2))

    def test_assignment_mode_picks_lex_smallest_assignment_sequence(self):
        plan = plan_broadcast(_three_terminal_tie_problem("assignment"))
        self.assertEqual(plan.total_bytes, 40)
        self.assertEqual(plan.packet_count, 2)
        # 三个并列划分的 assignment 分别为 (0,0,1) / (0,1,0) / (0,1,1)
        # 字典序最小是 (0,0,1) => {1,2} 一包，{3} 一包
        self.assertEqual(plan.canonical_assignment, (0, 0, 1))
        self.assertEqual(
            [pk.members for pk in plan.packets], [(1, 2), (3,)]
        )
        # 规范输出顺序：包内升序、包按最小编号升序
        self.assertTrue(
            all(pk.members == tuple(sorted(pk.members)) for pk in plan.packets)
        )
        self.assertLess(plan.packets[0].members[0], plan.packets[1].members[0])

    def test_blocks_mode_picks_lex_smallest_block_structure(self):
        plan = plan_broadcast(_three_terminal_tie_problem("blocks"))
        self.assertEqual(plan.total_bytes, 40)
        self.assertEqual(plan.packet_count, 2)
        # 块结构序列比较：((1,),(2,3)) 以单元素前缀 (1,) 最小
        self.assertEqual(
            [pk.members for pk in plan.packets], [(1,), (2, 3)]
        )
        # 由块顺序导出的 assignment 为 (0,1,1)
        self.assertEqual(plan.canonical_assignment, (0, 1, 1))

    def test_tie_break_does_not_change_cost_or_packet_count(self):
        pa = plan_broadcast(_three_terminal_tie_problem("assignment"))
        pb = plan_broadcast(_three_terminal_tie_problem("blocks"))
        self.assertEqual((pa.total_bytes, pa.packet_count), (pb.total_bytes, pb.packet_count))

    def test_default_tie_break_is_assignment(self):
        p = BroadcastProblem(
            terminals=[TerminalSpec(1, ["v"]), TerminalSpec(2, ["v"]), TerminalSpec(3, ["v"])],
            versions={"v": VersionSpec("v", 0, 10, (20, 100), max_slots=8)},
        )  # 不传 tie_break -> 默认 assignment
        plan = plan_broadcast(p)
        self.assertEqual(plan.tie_break, "assignment")
        self.assertEqual(plan.canonical_assignment, (0, 0, 1))


if __name__ == "__main__":
    unittest.main()
