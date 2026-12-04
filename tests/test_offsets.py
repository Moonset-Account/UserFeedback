"""候选路径自带代间整数平移时的求解行为。"""

from __future__ import annotations

import unittest
from fractions import Fraction

from copysource import Offset, Tick, solve
from tests._helpers import booklet, machine, original, page, path, sequence
from copysource.transform import apply_path


class InterGenerationOffsetTest(unittest.TestCase):
    def test_path_offsets_are_applied_and_page_crop_solved(self):
        m = machine("m", Fraction(3, 2), Fraction(3, 2))
        # 一条带代间偏移的路径：第 1 代后平移 (+2, -1)。
        p = path("p", m, m, offsets=(Offset(2, -1), Offset(0, 0)))
        seq = sequence(m, m)
        book = booklet("B1", seq)
        orig = original("O", (Tick(1, 1, 1), Tick(4, 4, 2)))
        obs = []
        for tick in orig.ticks:
            x, y = apply_path(p, tick.x, tick.y)
            obs.append(Tick(x + 5, y + 5, tick.label))
        pg = page("P1", "B1", [p], obs)
        result = solve([orig], [book], [pg])
        self.assertEqual(result.possible_originals["P1"], ("O",))
        self.assertEqual(result.pages["P1"].options[0].dx, 5)
        self.assertEqual(result.pages["P1"].options[0].dy, 5)

    def test_path_offsets_do_not_change_shared_sequence_identity(self):
        # 两页使用同一机器序列但不同的代间偏移，仍属同一册共用序列。
        m = machine("m", Fraction(3, 2), Fraction(3, 2))
        seq = sequence(m, m)
        book = booklet("B1", seq)
        orig = original("O", (Tick(2, 2, 1), Tick(6, 6, 2)))
        p1 = path("p1", m, m, offsets=(Offset(0, 0), Offset(0, 0)))
        p2 = path("p2", m, m, offsets=(Offset(1, 1), Offset(0, 0)))
        obs1 = [Tick(x + 3, y + 3, lab) for x, y, lab in
                (apply_path(p1, t.x, t.y) + (t.label,) for t in orig.ticks)]
        obs2 = [Tick(x + -2, y + -2, lab) for x, y, lab in
                (apply_path(p2, t.x, t.y) + (t.label,) for t in orig.ticks)]
        pa = page("P1", "B1", [p1], obs1)
        pb = page("P2", "B1", [p2], obs2)
        result = solve([orig], [book], [pa, pb])
        self.assertTrue(result.booklets["B1"].satisfied)
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))


if __name__ == "__main__":
    unittest.main()
