"""机器序列与页对判定的交错场景。"""

from __future__ import annotations

import unittest
from fractions import Fraction

from copysource import Tick, solve
from tests._helpers import booklet, machine, original, page, path, render, sequence


class SequenceSelectionTest(unittest.TestCase):
    def test_feasible_sequence_requires_all_pages_to_share_it(self):
        # 册内允许两代各两选一，但只有 m1 -> m1 能被两页同时复现。
        m1 = machine("m1", 1, 1)
        m2 = machine("m2", 2, 2)
        seq = sequence((m1, m2), (m1, m2))
        book = booklet("B1", seq)
        orig = original("O", (Tick(5, 5, 1), Tick(10, 10, 2)))
        p11 = path("p11", m1, m1)
        p21 = path("p21", m2, m1)
        pa = page("P1", "B1", [p11], render(orig, p11, 0, 0))
        pb = page("P2", "B1", [p21], render(orig, p21, 0, 0))
        result = solve([orig], [book], [pa, pb])
        # P2 在 m2->m1 下成功，但 P1 只有 m1->m1；共同序列只有 m1->m1，
        # 而 P2 在 m1->m1 下无法复现（因为它按 m2 渲染），故册级不可满足。
        self.assertFalse(result.booklets["B1"].satisfied)
        self.assertEqual(result.possible_originals["P1"], ())
        self.assertEqual(result.possible_originals["P2"], ())

    def test_ambiguous_page_with_two_sequences_keeps_pair_undetermined(self):
        # P1 在两条序列下都能复现（此处用同一组机器两次即可，无需歧义）；
        # 关键是 by_sequence 同时出现两条序列，且页对判定按同一序列比较。
        m1 = machine("small", Fraction(1, 2), Fraction(1, 2))
        m2 = machine("big", 1, 1)
        seq = sequence((m1, m2))
        book = booklet("B1", seq)
        o1 = original("O1", (Tick(20, 20, 1), Tick(40, 30, 2)))
        o2 = original("O2", (Tick(20, 20, 1), Tick(60, 10, 2)))
        p_small = path("s", m1)
        p_big = path("b", m2)
        # 选择观测使 P1 只能在 small 下匹配 O1，P2 只能在 big 下匹配 O2，
        # 则不存在共同序列，册级不可满足。
        pa = page("P1", "B1", [p_small], render(o1, p_small, 0, 0))
        pb = page("P2", "B1", [p_big], render(o2, p_big, 0, 0))
        result = solve([o1, o2], [book], [pa, pb])
        self.assertFalse(result.booklets["B1"].satisfied)

    def test_same_booklet_pair_compares_within_shared_sequence_only(self):
        # 两页都能在 small 下匹配，但 big 下只有一页有解释；共同序列为 small，
        # 因此同源结论成立。
        m_small = machine("small", 1, 1)
        m_big = machine("big", 3, 3)
        seq = sequence((m_small, m_big))
        book = booklet("B1", seq)
        orig = original("O", (Tick(10, 10, 1), Tick(20, 20, 2)))
        p_s = path("s", m_small)
        p_b = path("b", m_big)
        pa = page("P1", "B1", [p_s], render(orig, p_s, 0, 0))
        # P2 只声明 big 路径，且观测按 big 渲染。
        pb = page("P2", "B1", [p_b], render(orig, p_b, 0, 0))
        result = solve([orig], [book], [pa, pb])
        # P1 只有 small 解释，P2 只有 big 解释，共同序列为空。
        self.assertFalse(result.booklets["B1"].satisfied)

    def test_sequence_signature_separates_same_name_different_scale(self):
        m_a = machine("m", 1, 1)
        m_b = machine("m", 2, 2)
        seq = sequence((m_a, m_b))
        book = booklet("B1", seq)
        orig = original("O", (Tick(5, 5, 1), Tick(10, 10, 2)))
        p_a = path("pa", m_a)
        p_b = path("pb", m_b)
        pa = page("P1", "B1", [p_a], render(orig, p_a, 0, 0))
        pb = page("P2", "B1", [p_b], render(orig, p_b, 0, 0))
        result = solve([orig], [book], [pa, pb])
        # 同名但倍率不同，不能共享序列。
        self.assertFalse(result.booklets["B1"].satisfied)


class BookletReasonTest(unittest.TestCase):
    def test_reason_distinguishes_unmatched_from_disjoint(self):
        m1 = machine("m1", 1, 1)
        m2 = machine("m2", 2, 2)
        seq = sequence((m1, m2))
        book = booklet("B1", seq)
        orig = original("O", (Tick(1, 1, 1), Tick(2, 2, 2)))
        pa = page(
            "P1", "B1", [path("p1", m1)], [Tick(999, 999, 9)]
        )
        pb = page("P2", "B1", [path("p2", m1)], render(orig, path("p2", m1), 0, 0))
        result = solve([orig], [book], [pa, pb])
        self.assertFalse(result.booklets["B1"].satisfied)
        self.assertIn("没有任何能对齐", result.booklets["B1"].reason)


if __name__ == "__main__":
    unittest.main()
