"""擦除评估与重合窗口去重的单元测试。"""

import unittest

from interleave_scheduler import (
    Codeword,
    ErasureWindow,
    Placement,
    Problem,
    Schedule,
    WindowGroup,
    erasure_counts_for_group,
    evaluate_problem,
)


def make_problem(windows, groups, codewords=None, availability=None):
    if codewords is None:
        codewords = (Codeword(id=1, symbols=2, deadline=3, max_erasures=10),)
    if availability is None:
        availability = {0: ("A",), 1: ("A",), 2: ("A",), 3: ("A",)}
    return Problem(
        codewords=tuple(codewords),
        availability=availability,
        windows=tuple(windows),
        groups=tuple(groups),
    )


class OverlapDedupTests(unittest.TestCase):
    def test_two_overlapping_windows_cover_same_symbol_once(self):
        # w_a = A[1,2]，w_b = A[2,3]，在时隙 2 重合。
        wa = ErasureWindow(line="A", start=1, end=2, id="wa")
        wb = ErasureWindow(line="A", start=2, end=3, id="wb")
        group = WindowGroup(id="g", windows=("wa", "wb"))
        problem = make_problem([wa, wb], [group])

        # 符号#0 在时隙1（仅 wa 覆盖）；符号#1 在时隙2（wa、wb 同时覆盖）。
        schedule = Schedule(
            (
                Placement(1, 0, slot=1, line="A"),
                Placement(1, 1, slot=2, line="A"),
            )
        )

        counts = erasure_counts_for_group(problem, schedule, 0)
        # 若按窗口命中相加会得到 3（wa 命中2个符号 + wb 命中2个，重合符号重复）；
        # 题面要求同一符号只算一次，因此正确结果是 2。
        self.assertEqual(counts, {1: 2})

        report = evaluate_problem(problem, schedule)
        cw_rep = report.for_codeword(1)
        self.assertEqual(cw_rep.worst_erasures, 2)
        self.assertEqual(len(cw_rep.worst_hits), 1)
        hit = cw_rep.worst_hits[0]
        self.assertEqual(hit.group_id, "g")
        self.assertEqual(hit.erased_symbol_indices, (0, 1))
        # 两个窗口都实际覆盖了该码字的符号，故“对应窗口”都应列出。
        self.assertEqual(set(hit.covering_window_ids), {"wa", "wb"})

    def test_identical_duplicate_windows_count_symbol_once(self):
        w1 = ErasureWindow(line="A", start=1, end=1, id="w1")
        w2 = ErasureWindow(line="A", start=1, end=1, id="w2")
        group = WindowGroup(id="g", windows=("w1", "w2"))
        problem = make_problem([w1, w2], [group])
        schedule = Schedule((Placement(1, 0, slot=1, line="A"),))
        self.assertEqual(erasure_counts_for_group(problem, schedule, 0), {1: 1})

    def test_windows_on_different_lines_are_distinct_resources(self):
        wA = ErasureWindow(line="A", start=0, end=1, id="wA")
        wB = ErasureWindow(line="B", start=0, end=1, id="wB")
        group = WindowGroup(id="g", windows=("wA", "wB"))
        availability = {0: ("A", "B"), 1: ("A", "B")}
        problem = make_problem(
            [wA, wB],
            [group],
            codewords=(Codeword(id=1, symbols=2, deadline=1, max_erasures=2),),
            availability=availability,
        )
        # 两个符号同拍并发，分别走 A、B，各自只被对应线路窗口擦除。
        schedule = Schedule(
            (
                Placement(1, 0, slot=0, line="A"),
                Placement(1, 1, slot=0, line="B"),
            )
        )
        self.assertEqual(erasure_counts_for_group(problem, schedule, 0), {1: 2})

    def test_worst_case_picks_max_group_and_lists_only_that_group(self):
        w1 = ErasureWindow(line="A", start=1, end=1, id="w1")
        w2 = ErasureWindow(line="A", start=2, end=2, id="w2")
        g_small = WindowGroup(id="g_small", windows=("w1",))
        g_big = WindowGroup(id="g_big", windows=("w1", "w2"))
        problem = make_problem([w1, w2], [g_small, g_big])
        schedule = Schedule(
            (
                Placement(1, 0, slot=1, line="A"),
                Placement(1, 1, slot=2, line="A"),
            )
        )
        report = evaluate_problem(problem, schedule)
        rep = report.for_codeword(1)
        self.assertEqual(rep.worst_erasures, 2)
        self.assertEqual(tuple(h.group_id for h in rep.worst_hits), ("g_big",))
        self.assertTrue(rep.recoverable)  # 容量 10


if __name__ == "__main__":
    unittest.main()
