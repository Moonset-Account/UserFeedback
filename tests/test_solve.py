"""求解器场景测试：正常场景、边界条件与交织/并发/窗口交错。"""

import unittest

from interleave_scheduler import (
    Codeword,
    ErasureWindow,
    NoFeasibleSchedule,
    Placement,
    Problem,
    WindowGroup,
    solve_problem,
    solve_problem_strict,
    schedule_tie_key,
)


def cw(cid, n, deadline, cap):
    return Codeword(id=cid, symbols=n, deadline=deadline, max_erasures=cap)


def solve(codewords, availability, windows=(), groups=()):
    problem = Problem(
        codewords=tuple(codewords),
        availability=availability,
        windows=tuple(windows),
        groups=tuple(groups),
    )
    return solve_problem(problem), problem


class BasicScheduleTests(unittest.TestCase):
    def test_two_lines_concurrent_compacts_four_symbols_into_two_slots(self):
        # 2 个码字各 2 符号；每时隙两条线路 -> 4 符号最少占 2 个时隙。
        result, _ = solve(
            [cw(1, 2, deadline=1, cap=0), cw(2, 2, deadline=1, cap=0)],
            {0: ("A", "B"), 1: ("A", "B")},
        )
        self.assertTrue(result.feasible, result)
        sched = result.require_schedule()
        self.assertEqual(sched.last_slot, 1)
        self.assertEqual(sched.word, (1, 1, 2, 2))  # 编号字典序最小交织
        # 时隙 0 有两个符号同拍并发，分别占用两条线路。
        slot0 = [p for p in sched.placements if p.slot == 0]
        self.assertEqual({p.line for p in slot0}, {"A", "B"})
        self.assertEqual(len(slot0), 2)
        # 每个码字内符号下标严格按 0,1 出现（原顺序保持）。
        for cid in (1, 2):
            indices = [p.symbol_index for p in sched.placements_of(cid)]
            self.assertEqual(indices, [0, 1])

    def test_single_line_serial_needs_n_slots(self):
        result, _ = solve(
            [cw(1, 3, deadline=10, cap=0)],
            {t: ("A",) for t in range(6)},
        )
        self.assertTrue(result.feasible)
        sched = result.require_schedule()
        self.assertEqual(sched.last_slot, 2)
        self.assertEqual([(p.slot, p.line) for p in sched.placements],
                         [(0, "A"), (1, "A"), (2, "A")])

    def test_tight_deadline_pinned_to_earliest_slot_with_concurrency(self):
        # 码字1 的 2 个符号必须在时隙 0 到齐；时隙0 恰有两条线路并发。
        result, _ = solve(
            [cw(1, 2, deadline=0, cap=0), cw(2, 2, deadline=5, cap=0)],
            {0: ("A", "B"), 1: ("A", "B"), 2: ("A", "B"), 3: ("A", "B")},
        )
        self.assertTrue(result.feasible)
        sched = result.require_schedule()
        cw1_slots = {p.slot for p in sched.placements_of(1)}
        self.assertEqual(cw1_slots, {0})
        self.assertLessEqual(sched.last_slot, 1)

    def test_deadline_is_inclusive(self):
        # 只有时隙 1、2 可用（无时隙0），单线路；2 个符号截止时隙 2 可行。
        result, _ = solve(
            [cw(1, 2, deadline=2, cap=0)],
            {1: ("A",), 2: ("A",)},
        )
        self.assertTrue(result.feasible)
        self.assertEqual(result.require_schedule().last_slot, 2)

    def test_codeword_order_in_input_does_not_change_tie_break(self):
        # 输入中码字顺序颠倒，结果仍按编号字典序打破并列。
        r1, _ = solve([cw(1, 1, 3, 0), cw(2, 1, 3, 0)],
                      {0: ("A", "B"), 1: ("A", "B")})
        r2, _ = solve([cw(2, 1, 3, 0), cw(1, 1, 3, 0)],
                      {0: ("A", "B"), 1: ("A", "B")})
        self.assertEqual(r1.require_schedule().word, (1, 2))
        self.assertEqual(r2.require_schedule().word, (1, 2))
        self.assertEqual(schedule_tie_key(r1.schedule), schedule_tie_key(r2.schedule))


class WindowAndGroupTests(unittest.TestCase):
    def test_schedule_routes_around_full_line_window_under_zero_capacity(self):
        # A 线路在时隙 0..3 全被擦除；cap=0 意味着所有符号必须走 B。
        wA = ErasureWindow(line="A", start=0, end=3, id="wA")
        g = WindowGroup(id="gA", windows=("wA",))
        result, _ = solve(
            [cw(1, 2, deadline=3, cap=0), cw(2, 2, deadline=3, cap=0)],
            {t: ("A", "B") for t in range(4)},
            windows=[wA],
            groups=[g],
        )
        self.assertTrue(result.feasible, result)
        sched = result.require_schedule()
        self.assertEqual(sched.last_slot, 3)  # B 线路串行 4 个符号
        self.assertTrue(all(p.line == "B" for p in sched.placements))
        self.assertTrue(result.report.all_recoverable)
        for rep in result.report.codeword_reports:
            self.assertEqual(rep.worst_erasures, 0)

    def test_all_groups_must_be_survived(self):
        # 两组窗口分别封锁 A 的前两段与 B 的后两段；cap=0 要求完全避开。
        # 4 个符号恰好只能落在 4 个干净资源上：(0,B),(1,B),(2,A),(3,A)。
        wA = ErasureWindow(line="A", start=0, end=1, id="wA")
        wB = ErasureWindow(line="B", start=2, end=3, id="wB")
        gA = WindowGroup(id="gA", windows=("wA",))
        gB = WindowGroup(id="gB", windows=("wB",))
        result, problem = solve(
            [cw(1, 2, deadline=3, cap=0), cw(2, 2, deadline=3, cap=0)],
            {t: ("A", "B") for t in range(4)},
            windows=[wA, wB],
            groups=[gA, gB],
        )
        self.assertTrue(result.feasible, result)
        sched = result.require_schedule()
        self.assertEqual(
            [(p.codeword_id, p.symbol_index, p.slot, p.line) for p in sched.placements],
            [(1, 0, 0, "B"), (1, 1, 1, "B"), (2, 0, 2, "A"), (2, 1, 3, "A")],
        )
        self.assertEqual(sched.last_slot, 3)
        # 独立复核：对每个组都没有擦除。
        from interleave_scheduler import erasure_counts_for_group

        for gi in range(len(problem.groups)):
            counts = erasure_counts_for_group(problem, sched, gi)
            self.assertEqual(sum(counts.values()), 0, f"group {gi} 有擦除")

    def test_overlapping_windows_in_one_group_dedup_makes_feasible(self):
        # 同一符号被两段重合窗口同时覆盖，只计一次 -> cap=1 仍可恢复。
        w1 = ErasureWindow(line="A", start=1, end=2, id="w1")
        w2 = ErasureWindow(line="A", start=1, end=2, id="w2")
        g = WindowGroup(id="g", windows=("w1", "w2"))
        result, _ = solve(
            [cw(1, 2, deadline=1, cap=1)],
            {0: ("A",), 1: ("A",)},
            windows=[w1, w2],
            groups=[g],
        )
        self.assertTrue(result.feasible, result)
        rep = result.report.for_codeword(1)
        self.assertEqual(rep.worst_erasures, 1)
        self.assertEqual(rep.worst_hits[0].erased_symbol_indices, (1,))

    def test_sample_like_interleaving_with_two_groups(self):
        # 与 examples/sample_problem.json 同构的断言（5 符号）。
        w1 = ErasureWindow(line="A", start=1, end=2, id="w1")
        w2 = ErasureWindow(line="B", start=2, end=3, id="w2")
        w3 = ErasureWindow(line="A", start=2, end=3, id="w3")
        g_overlap = WindowGroup(id="g_overlap", windows=("w1", "w3"))
        g_lines = WindowGroup(id="g_lines", windows=("w1", "w2"))
        result, _ = solve(
            [cw(1, 3, deadline=4, cap=1), cw(2, 2, deadline=4, cap=1)],
            {0: ("A",), 1: ("A", "B"), 2: ("A", "B"), 3: ("A", "B"), 4: ("A",)},
            windows=[w1, w2, w3],
            groups=[g_overlap, g_lines],
        )
        self.assertTrue(result.feasible, result)
        sched = result.require_schedule()
        self.assertEqual(sched.last_slot, 3)  # M=2 时三组覆盖资源导致鸽巢不可行
        self.assertEqual(sched.word, (1, 1, 1, 2, 2))
        report = result.report
        self.assertEqual(report.for_codeword(1).worst_erasures, 1)
        self.assertEqual(report.for_codeword(2).worst_erasures, 1)
        self.assertTrue(report.all_recoverable)

    def test_infeasible_when_window_covers_every_resource_beyond_capacity(self):
        w = ErasureWindow(line="A", start=0, end=1, id="w")
        g = WindowGroup(id="g", windows=("w",))
        result, _ = solve(
            [cw(1, 2, deadline=1, cap=0)],
            {0: ("A",), 1: ("A",)},
            windows=[w],
            groups=[g],
        )
        self.assertFalse(result.feasible)
        self.assertIsNone(result.schedule)
        with self.assertRaises(NoFeasibleSchedule):
            solve_problem_strict(
                Problem(
                    codewords=(cw(1, 2, 1, 0),),
                    availability={0: ("A",), 1: ("A",)},
                    windows=(w,),
                    groups=(g,),
                )
            )


class BoundaryTests(unittest.TestCase):
    def test_total_exactly_fourteen_symbols_two_lines(self):
        codewords = [cw(i, 2, deadline=6, cap=10) for i in range(1, 8)]  # 7*2=14
        availability = {t: ("A", "B") for t in range(7)}  # 7 拍 * 2 = 14 资源
        result, _ = solve(codewords, availability)
        self.assertTrue(result.feasible, result)
        sched = result.require_schedule()
        self.assertEqual(len(sched.placements), 14)
        self.assertEqual(sched.last_slot, 6)
        # 记忆化 DP 只在 M=6 这一档展开，状态数应远小于 14! 交织枚举。
        self.assertGreater(result.states_explored, 0)
        self.assertLess(result.states_explored, 5000)

    def test_fourteen_symbols_single_codeword_single_line(self):
        result, _ = solve(
            [cw(1, 14, deadline=13, cap=13)],
            {t: ("A",) for t in range(14)},
        )
        self.assertTrue(result.feasible)
        sched = result.require_schedule()
        self.assertEqual(sched.last_slot, 13)
        self.assertEqual(len(sched.placements), 14)
        self.assertEqual([p.symbol_index for p in sched.placements], list(range(14)))

    def test_fifteen_symbols_rejected_by_scope(self):
        with self.assertRaises(Exception):
            Problem(
                codewords=(cw(1, 15, deadline=15, cap=0),),
                availability={t: ("A",) for t in range(16)},
            )

    def test_duplicate_codeword_ids_rejected(self):
        with self.assertRaises(Exception):
            Problem(
                codewords=(cw(1, 1, 0, 0), cw(1, 1, 0, 0)),
                availability={0: ("A",)},
            )

    def test_group_reference_to_unknown_window_rejected(self):
        with self.assertRaises(Exception):
            Problem(
                codewords=(cw(1, 1, 0, 0),),
                availability={0: ("A",)},
                windows=(ErasureWindow(line="A", start=0, end=0, id="w1"),),
                groups=(WindowGroup(id="g", windows=("missing",)),),
            )

    def test_window_start_after_end_rejected(self):
        with self.assertRaises(Exception):
            ErasureWindow(line="A", start=3, end=1, id="bad")


if __name__ == "__main__":
    unittest.main()
