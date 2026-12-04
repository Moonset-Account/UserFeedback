"""求解器场景测试：正常同源、不同源、待定页对双凭据、共用机器序列、逐代舍入。"""

from __future__ import annotations

import unittest
from copysource import Tick, solve
from tests._helpers import booklet, machine, original, page, path, render, sequence


def _orig_a():
    # A 的刻度间距恰好也是 (10,10)，用于制造仅凭位置无法区分的歧义。
    return original("A", (Tick(10, 10, 1), Tick(20, 20, 2), Tick(40, 10, 3)))


def _orig_b():
    return original("B", (Tick(12, 8, 1), Tick(24, 18, 2), Tick(44, 8, 3)))


ONE = machine("one", 1, 1)


class DeterminedPageTest(unittest.TestCase):
    """编号清晰的页面应唯一锁定原稿。"""

    def setUp(self):
        self.seq = sequence(ONE)
        self.book = booklet("B1", self.seq)
        self.p = path("p", ONE)

    def test_single_page_unique_original(self):
        obs_a = render(_orig_a(), self.p, 3, -2)
        pg = page("P1", "B1", [self.p], obs_a)
        result = solve([_orig_a(), _orig_b()], [self.book], [pg])
        self.assertEqual(result.possible_originals["P1"], ("A",))
        self.assertTrue(result.pages["P1"].determined)

    def test_rendered_observation_reproduces_with_reported_offset(self):
        obs_a = render(_orig_a(), self.p, 7, 4)
        pg = page("P1", "B1", [self.p], obs_a)
        result = solve([_orig_a()], [self.book], [pg])
        option = result.pages["P1"].options[0]
        self.assertEqual((option.dx, option.dy), (7, 4))

    def test_no_match_yields_empty_original_set(self):
        pg = page("P1", "B1", [self.p], [Tick(999, 999, 1), Tick(1000, 999, 2)])
        result = solve([_orig_a(), _orig_b()], [self.book], [pg])
        self.assertEqual(result.possible_originals["P1"], ())
        self.assertIn("没有任何候选原稿能对齐", result.pages["P1"].note)


class SameSourcePairTest(unittest.TestCase):
    def setUp(self):
        self.seq = sequence(ONE)
        self.book = booklet("B1", self.seq)
        self.p = path("p", ONE)

    def test_two_pages_from_same_original_are_necessary_same(self):
        pa = page("P1", "B1", [self.p], render(_orig_a(), self.p, 1, 1))
        pb = page("P2", "B1", [self.p], render(_orig_a(), self.p, 5, -3))
        result = solve([_orig_a(), _orig_b()], [self.book], [pa, pb])
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))
        self.assertEqual(result.undetermined_pairs, ())
        pair = result.pair("P1", "P2")
        self.assertEqual(pair.status, "always_same")
        self.assertTrue(pair.necessary_same)
        self.assertEqual(len(pair.evidence), 1)
        self.assertEqual(pair.evidence[0].relation, "same")

    def test_pages_from_different_originals_are_never_same(self):
        pa = page("P1", "B1", [self.p], render(_orig_a(), self.p, 0, 0))
        pb = page("P2", "B1", [self.p], render(_orig_b(), self.p, 0, 0))
        result = solve([_orig_a(), _orig_b()], [self.book], [pa, pb])
        self.assertEqual(result.necessary_same_pairs, ())
        self.assertEqual(result.pair("P1", "P2").status, "never_same")

    def test_three_pages_pairwise(self):
        origs = [_orig_a(), _orig_b()]
        pages = [
            page("P1", "B1", [self.p], render(_orig_a(), self.p, 0, 0)),
            page("P2", "B1", [self.p], render(_orig_a(), self.p, 2, 2)),
            page("P3", "B1", [self.p], render(_orig_b(), self.p, 1, 1)),
        ]
        result = solve(origs, [self.book], pages)
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))
        self.assertEqual(result.pair("P1", "P3").status, "never_same")
        self.assertEqual(result.pair("P2", "P3").status, "never_same")


class UndeterminedPairEvidenceTest(unittest.TestCase):
    """待定页对必须同时给出同源与不同源两种可复核凭据。"""

    def setUp(self):
        self.seq = sequence(ONE)
        self.book = booklet("B1", self.seq)
        self.one = path("p", ONE)

    def test_pair_with_ambiguous_originals_has_both_evidence(self):
        # 原稿 1 与原稿 2 刻度的相对结构不同，但页面只看到编号不清的单个刻度，
        # 因而两稿都可能；再配一页明确来自原稿 1，形成待定页对。
        o1 = original("O1", (Tick(10, 10, 1), Tick(20, 25, 2)))
        o2 = original("O2", (Tick(10, 10, 1), Tick(20, 30, 2)))
        ambiguous = page("P1", "B1", [self.one], [Tick(13, 13, None)])
        firm = page("P2", "B1", [self.one], render(o1, self.one, 2, 2))
        result = solve([o1, o2], [self.book], [ambiguous, firm])
        self.assertEqual(set(result.possible_originals["P1"]), {"O1", "O2"})
        self.assertEqual(result.possible_originals["P2"], ("O1",))
        pair = result.pair("P1", "P2")
        self.assertEqual(pair.status, "undetermined")
        relations = [e.relation for e in pair.evidence]
        self.assertEqual(relations, ["same", "different"])
        same, different = pair.evidence
        self.assertEqual(same.page_a_option.original_id, "O1")
        self.assertEqual(same.page_b_option.original_id, "O1")
        self.assertNotEqual(
            different.page_a_option.original_id,
            different.page_b_option.original_id,
        )

    def test_ambivalent_page_never_necessary_same_with_itself(self):
        o1 = original("O1", (Tick(10, 10, 1), Tick(20, 25, 2)))
        o2 = original("O2", (Tick(10, 10, 1), Tick(20, 30, 2)))
        ambiguous = page("P1", "B1", [self.one], [Tick(13, 13, None)])
        result = solve([o1, o2], [self.book], [ambiguous])
        self.assertEqual(len(result.possible_originals["P1"]), 2)


class SharedMachineSequenceTest(unittest.TestCase):
    """同一册必须共用机器序列；机器序列在册内取交集。"""

    def test_page_using_unshared_machine_is_rejected(self):
        m1 = machine("m1", 1, 1)
        m2 = machine("m2", 2, 2)
        seq = sequence((m1, m2))
        book = booklet("B1", seq)
        # P1 只能用 m1，P2 只能用 m2：册内没有共同机器序列。
        p1 = path("p1", m1)
        p2 = path("p2", m2)
        orig = REJECT_ORIG()
        pa = page("P1", "B1", [p1], render(orig, p1, 0, 0))
        pb = page("P2", "B1", [p2], render(orig, p2, 0, 0))
        result = solve([orig], [book], [pa, pb])
        self.assertFalse(result.booklets["B1"].satisfied)
        self.assertEqual(result.possible_originals["P1"], ())
        self.assertEqual(result.possible_originals["P2"], ())
        # 不可行序列下的解释不能污染页面的可用假设。
        self.assertEqual(result.pages["P1"].options, ())
        self.assertEqual(result.pair("P1", "P2").status, "no_hypothesis")

    def test_shared_machine_makes_both_pages_feasible(self):
        m1 = machine("m1", 1, 1)
        m2 = machine("m2", 2, 2)
        seq = sequence((m1, m2))
        book = booklet("B1", seq)
        orig = REJECT_ORIG()
        p1 = path("p1", m1)
        p2 = path("p2", m1)
        pa = page("P1", "B1", [p1], render(orig, p1, 0, 0))
        pb = page("P2", "B1", [p2], render(orig, p1, 1, 0))
        result = solve([orig], [book], [pa, pb])
        self.assertTrue(result.booklets["B1"].satisfied)
        self.assertEqual(
            result.booklets["B1"].feasible_machine_sequences, (("m1",),)
        )
        self.assertEqual(result.necessary_same_pairs, (("P1", "P2"),))


def REJECT_ORIG():
    return original("O", (Tick(0, 0, 1), Tick(10, 10, 2)))


class DifferentPathSameOriginalTest(unittest.TestCase):
    """同册允许每页选不同但都落在共用序列中的路径（例如同代可选机器等价）。"""

    def test_candidate_path_not_in_sequence_reason(self):
        m = machine("m", 3, 3)
        other = machine("other", 5, 5)
        seq = sequence(m)
        book = booklet("B1", seq)
        orig = REJECT_ORIG()
        good = path("good", m)
        bad = path("bad", other)
        pg = page("P1", "B1", [good, bad], render(orig, good, 0, 0))
        result = solve([orig], [book], [pg])
        self.assertEqual(result.possible_originals["P1"], ("O",))
        rejected = {pid: reason for pid, reason in result.pages["P1"].rejected_paths}
        self.assertIn("bad", rejected)
        self.assertIn("不在共用序列允许集合", rejected["bad"])


if __name__ == "__main__":
    unittest.main()
