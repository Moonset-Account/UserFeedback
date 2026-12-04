"""匹配层测试：编号锚定、无编号刻度的单射匹配、整数平移、不可行路径。"""

from __future__ import annotations

import unittest
from fractions import Fraction

from copysource import Tick, find_translations, transform_ticks
from copysource.model import CandidateOriginal, CandidatePath, Machine


def model(orig, path):
    return transform_ticks(path, orig.ticks)


class TranslationMatchingTest(unittest.TestCase):
    def setUp(self):
        self.m = Machine("m", Fraction(1), Fraction(1))
        self.p = CandidatePath("p", (self.m,))
        self.orig = CandidateOriginal(
            "O", (Tick(10, 10, 1), Tick(20, 20, 2), Tick(30, 5, 3))
        )
        self.mdl = model(self.orig, self.p)

    def test_labeled_ticks_pin_single_translation(self):
        obs = [Tick(15, 12, 1), Tick(25, 22, 2)]
        results = find_translations(obs, self.mdl)
        self.assertEqual([(r.dx, r.dy) for r in results], [(5, 2)])
        mapping = {m.observed_index: m.model_index for m in results[0].matches}
        self.assertEqual(mapping, {0: 0, 1: 1})

    def test_wrong_label_is_infeasible(self):
        obs = [Tick(15, 12, 2), Tick(25, 22, 1)]
        self.assertEqual(find_translations(obs, self.mdl), ())

    def test_duplicate_label_across_model_is_infeasible(self):
        # 上游模型对象已拒绝重复编号；这里绕过构造器，直接检验匹配层兜底。
        bd = ((10, 10, 1), (20, 10, 1))
        obs = [Tick(11, 11, 1)]
        self.assertEqual(find_translations(obs, bd), ())

    def test_unlabeled_tick_uses_injective_matching(self):
        obs = [Tick(15, 12, 1), Tick(25, 22, None)]
        results = find_translations(obs, self.mdl)
        self.assertEqual(len(results), 1)
        mapping = {m.observed_index: m.model_index for m in results[0].matches}
        # 无编号刻度必须落在某个尚未被锚定的模型刻度上。
        self.assertEqual(mapping[1], 1)

    def test_fully_unlabeled_page_admits_translation_that_aligns_all_ticks(self):
        # 观测两点间距 (10,10)，模型中只有 (10,10)->(20,20) 这一对间距相同，
        # 因此只有 dx=dy=0 可行；(30,5) 无法与任一观测点组成同间距的平移。
        obs = [Tick(10, 10, None), Tick(20, 20, None)]
        results = find_translations(obs, self.mdl)
        self.assertEqual([(r.dx, r.dy) for r in results], [(0, 0)])

    def test_every_visible_tick_must_match_some_model_tick(self):
        obs = [Tick(15, 12, 1), Tick(99, 99, None)]
        self.assertEqual(find_translations(obs, self.mdl), ())

    def test_integer_translation_only(self):
        obs = [Tick(Fraction(15, 2), 12, 1)]
        self.assertEqual(find_translations(obs, self.mdl), ())

    def test_results_sorted_and_deterministic(self):
        obs = [Tick(30, 5, None)]
        results = find_translations(obs, self.mdl)
        self.assertEqual(
            [(r.dx, r.dy) for r in results],
            sorted((r.dx, r.dy) for r in results),
        )
        again = find_translations(obs, self.mdl)
        self.assertEqual(results, again)


if __name__ == "__main__":
    unittest.main()
