"""边界与交错场景：多代舍入、整数平移裁边、跨册页对、输入校验。"""

from __future__ import annotations

import json
import unittest
from fractions import Fraction

from copysource import (
    CandidatePath,
    Page,
    Tick,
    solve,
)
from tests._helpers import booklet, machine, original, page, path, render, sequence


def two_gen():
    m1 = machine("g1", Fraction(3, 2), Fraction(3, 2))
    m2 = machine("g2", Fraction(3, 2), Fraction(3, 2))
    return m1, m2


class MultiGenerationTest(unittest.TestCase):
    """两代同一台机器必须逐次舍入，页面才能被正确解释。"""

    def test_page_rendered_with_successive_rounding_matches(self):
        m1, _m2 = two_gen()
        p = path("p", m1, m1)
        seq = sequence(m1, m1)
        book = booklet("B1", seq)
        orig = original(
            "O", (Tick(1, 1, 1), Tick(5, 3, 2), Tick(9, 7, 3))
        )
        obs = render(orig, p, -1, 4)
        # x=1 ->2 ->3，y=1 ->2 ->3；x=5 ->8 ->12，y=3 ->5 ->8 ...
        pg = page("P1", "B1", [p], obs)
        result = solve([orig], [book], [pg])
        self.assertEqual(result.possible_originals["P1"], ("O",))
        option = result.pages["P1"].options[0]
        self.assertEqual((option.dx, option.dy), (-1, 4))

    def test_single_rounding_model_would_not_reproduce_page(self):
        m, _ = two_gen()
        p_twice = path("twice", m, m)
        seq = sequence(m, m)
        book = booklet("B1", seq)
        orig = original("O", (Tick(1, 1, 1), Tick(5, 3, 2)))
        obs = render(orig, p_twice, 0, 0)
        # 若库错误地合并倍率（1*9/4 -> 2），就无法复现逐次舍入得到的 3。
        pg = page("P1", "B1", [p_twice], obs)
        result = solve([orig], [book], [pg])
        self.assertEqual(result.possible_originals["P1"], ("O",))
        self.assertEqual(obs[0].x, 3)
        self.assertEqual(obs[0].y, 3)


class IntegerCropOnlyTest(unittest.TestCase):
    def test_fractional_crop_offset_never_accepted(self):
        m = machine("m", 1, 1)
        p = path("p", m)
        seq = sequence(m)
        book = booklet("B1", seq)
        orig = original("O", (Tick(10, 10, 1), Tick(20, 20, 2)))
        obs = [Tick(Fraction(21, 2), 12, 1), Tick(Fraction(41, 2), 22, 2)]
        pg = page("P1", "B1", [p], obs)
        result = solve([orig], [book], [pg])
        self.assertEqual(result.possible_originals["P1"], ())


class CrossBookletTest(unittest.TestCase):
    def test_pages_in_different_booklets_can_still_be_same_origin(self):
        m = machine("m", 1, 1)
        seq = sequence(m)
        b1 = booklet("B1", seq)
        b2 = booklet("B2", seq)
        p = path("p", m)
        orig = original("O", (Tick(10, 10, 1), Tick(20, 15, 2)))
        pa = page("P1", "B1", [p], render(orig, p, 1, 1))
        pb = page("P2", "B2", [p], render(orig, p, 0, 0))
        result = solve([orig], [b1, b2], [pa, pb])
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))

    def test_booklets_use_different_sequences_independently(self):
        m_small = machine("small", Fraction(1, 2), Fraction(1, 2))
        m_big = machine("big", 2, 2)
        orig = original("O", (Tick(40, 40, 1), Tick(80, 20, 2)))
        p_small = path("ps", m_small)
        p_big = path("pb", m_big)
        seq_small = sequence(m_small)
        seq_big = sequence(m_big)
        b1 = booklet("B1", seq_small)
        b2 = booklet("B2", seq_big)
        pa = page("P1", "B1", [p_small], render(orig, p_small, 0, 0))
        pb = page("P2", "B2", [p_big], render(orig, p_big, 0, 0))
        result = solve([orig], [b1, b2], [pa, pb])
        # 两册各自满足各自序列，两页都来自 O。
        self.assertTrue(result.booklets["B1"].satisfied)
        self.assertTrue(result.booklets["B2"].satisfied)
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))


class ValidationTest(unittest.TestCase):
    def test_duplicate_ids_rejected(self):
        o = original("O", (Tick(1, 1, 1),))
        dup = original("O", (Tick(2, 2, 2),))
        m = machine("m", 1, 1)
        book = booklet("B1", sequence(m))
        p = path("p", m)
        pg = page("P1", "B1", [p], [Tick(1, 1, 1), Tick(2, 2, 2)])
        with self.assertRaises(ValueError):
            solve([o, dup], [book], [pg])

    def test_page_referencing_unknown_booklet_rejected(self):
        m = machine("m", 1, 1)
        book = booklet("B1", sequence(m))
        p = path("p", m)
        pg = page("P1", "B2", [p], [Tick(1, 1, 1)])
        with self.assertRaises(ValueError):
            solve([original("O", (Tick(1, 1, 1),))], [book], [pg])

    def test_duplicate_page_id_rejected(self):
        m = machine("m", 1, 1)
        book = booklet("B1", sequence(m))
        p = path("p", m)
        pg1 = page("P1", "B1", [p], [Tick(1, 1, 1)])
        pg2 = page("P1", "B1", [p], [Tick(2, 2, 2)])
        with self.assertRaises(ValueError):
            solve([original("O", (Tick(1, 1, 1),))], [book], [pg1, pg2])

    def test_page_needs_candidate_path(self):
        with self.assertRaises(ValueError):
            Page("P1", "B1", (), (Tick(1, 1, 1),))

    def test_path_offsets_length_must_match_generations(self):
        m = machine("m", 1, 1)
        with self.assertRaises(ValueError):
            CandidatePath("p", (m, m), (__import__("copysource").Offset(1, 1),))


class SerialisationTest(unittest.TestCase):
    def test_result_is_json_serialisable(self):
        m = machine("m", 1, 1)
        seq = sequence(m)
        book = booklet("B1", seq)
        p = path("p", m)
        o1 = original("O1", (Tick(10, 10, 1), Tick(20, 25, 2)))
        o2 = original("O2", (Tick(10, 18, 1), Tick(20, 30, 2)))
        ambiguous = page("P1", "B1", [p], [Tick(13, 13, None)])
        firm = page("P2", "B1", [p], render(o1, p, 2, 2))
        result = solve([o1, o2], [book], [ambiguous, firm])
        payload = result.to_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("undetermined_pairs", payload)
        self.assertEqual(
            [e["relation"] for e in payload["pairs"][0]["evidence"]],
            ["same", "different"],
        )
        self.assertGreater(len(text), 0)

    def test_no_hypothesis_pair_status(self):
        m = machine("m", 1, 1)
        seq = sequence(m)
        book = booklet("B1", seq)
        p = path("p", m)
        orig = original("O", (Tick(10, 10, 1), Tick(20, 20, 2)))
        pa = page("P1", "B1", [p], [Tick(10, 10, 1), Tick(20, 20, 2)])
        pb = page("P2", "B1", [p], [Tick(999, 999, 9)])
        result = solve([orig], [book], [pa, pb])
        self.assertEqual(result.pair("P1", "P2").status, "no_hypothesis")


if __name__ == "__main__":
    unittest.main()
