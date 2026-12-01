import unittest

import _bootstrap  # noqa: F401

from auth_codebook.perception import (
    ConfusionMap,
    Edit,
    legal_perceptions,
    transform_boundaries,
)


class TestConfusionMap(unittest.TestCase):
    def test_basic_class_assignment_is_stable(self):
        cm = ConfusionMap(
            vocabulary=["a", "b", "c", "d"],
            confusable_groups=[["b", "d"]],
        )
        self.assertEqual(cm.class_of("b"), cm.class_of("d"))
        self.assertNotEqual(cm.class_of("a"), cm.class_of("b"))
        # 单音节类的代表即自身
        self.assertEqual(cm.canonical_of_class(cm.class_of("a")), "a")
        self.assertEqual(
            cm.canonical_of_class(cm.class_of("b")), "b"
        )
        self.assertEqual(
            sorted(cm.members_of(cm.class_of("d"))), ["b", "d"]
        )

    def test_declared_groups_sorted_by_first_vocab_position(self):
        cm1 = ConfusionMap(
            ["a", "b", "c", "d"], [["c", "d"], ["a", "b"]]
        )
        cm2 = ConfusionMap(
            ["a", "b", "c", "d"], [["a", "b"], ["c", "d"]]
        )
        self.assertEqual(
            [cm1.class_of(s) for s in "abcd"],
            [cm2.class_of(s) for s in "abcd"],
        )

    def test_rejects_overlapping_and_foreign_groups(self):
        with self.assertRaises(ValueError):
            ConfusionMap(["a", "b", "c"], [["a", "b"], ["b", "c"]])
        with self.assertRaises(ValueError):
            ConfusionMap(["a"], [["a", "z"]])
        with self.assertRaises(ValueError):
            ConfusionMap(["a", "a"])
        with self.assertRaises(ValueError):
            ConfusionMap([])
        with self.assertRaises(ValueError):
            ConfusionMap(["a", "b"], [["a"]])

    def test_foreign_syllable_lookup(self):
        cm = ConfusionMap(["a"])
        with self.assertRaises(ValueError):
            cm.class_of("z")


class TestLegalPerceptions(unittest.TestCase):
    def setUp(self):
        # a/b 可听混，其余独立
        self.cm = ConfusionMap(
            ["a", "b", "c"], [["a", "b"]]
        )

    def test_exact_first_then_skips_then_repeats(self):
        percs = legal_perceptions(["a", "c"], self.cm)
        edits = [p.edit.render() for p in percs]
        self.assertEqual(edits[0], "exact")
        self.assertIn("skip@0", edits)
        self.assertIn("skip@1", edits)
        self.assertIn("repeat@0", edits)
        self.assertIn("repeat@1", edits)
        # 1 精确 + 2 漏读 + 2 重复 = 5（本数据下类元组互不相同）
        self.assertEqual(len(percs), 5)

    def test_confusable_syllables_collapse(self):
        # ["a"] 与 ["b"] 的精确听感类元组相同
        pa = legal_perceptions(["a"], self.cm)[0]
        pb = legal_perceptions(["b"], self.cm)[0]
        self.assertEqual(pa.classes, pb.classes)

    def test_dedup_keeps_first_edit_when_class_tuples_coincide(self):
        # 序列 [a, b]：skip@0 -> [b]，skip@1 -> [a]；
        # 因 a/b 同类，两者类元组相同，去重后只保留先枚举的 skip@0。
        percs = legal_perceptions(["a", "b"], self.cm)
        one_shot = [p for p in percs if len(p.classes) == 1]
        self.assertEqual(len(one_shot), 1)
        self.assertEqual(one_shot[0].edit, Edit("skip", 0))

    def test_repeat_doubles_and_skip_shrinks(self):
        percs = legal_perceptions(["c", "a"], self.cm)
        by_edit = {p.edit.render(): p for p in percs}
        self.assertEqual(
            by_edit["repeat@1"].produced, ("c", "a", "a")
        )
        self.assertEqual(by_edit["skip@0"].produced, ("a",))
        # 所有听感长度只可能是 n-1, n, n+1
        for p in percs:
            self.assertIn(len(p.produced), (1, 2, 3))

    def test_single_syllable_perceptions(self):
        percs = legal_perceptions(["c"], self.cm)
        kinds = sorted(p.edit.kind for p in percs)
        self.assertEqual(kinds, ["exact", "repeat", "skip"])
        skip = next(p for p in percs if p.edit.kind == "skip")
        self.assertEqual(skip.classes, ())
        self.assertEqual(skip.produced, ())

    def test_produced_syllables_preserved_for_replay(self):
        percs = legal_perceptions(["a", "c", "b"], self.cm)
        for p in percs:
            self.assertEqual(len(p.produced), len(p.classes))


class TestTransformBoundaries(unittest.TestCase):
    def test_exact_keeps_boundaries(self):
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("exact", -1)), (2, 5)
        )

    def test_skip_shifts_later_boundaries(self):
        # 词长 (2,3,1) -> 边界 (2,5)，共 6 音节
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("skip", 0)), (1, 4)
        )
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("skip", 3)), (2, 4)
        )

    def test_skip_at_boundary_merges_words(self):
        # 跳过位置 1（第一个词的尾音节）：边界 2 前移成 1，不重合
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("skip", 1)), (1, 4)
        )
        # 单音节词被跳过后边界重合，去重
        # 词长 (1,1,2) -> 边界 (1,2)，skip@1 后边界 (1,1) -> 去重为 (1,)
        self.assertEqual(
            transform_boundaries((1, 2), 4, Edit("skip", 1)), (1,)
        )

    def test_repeat_shifts_later_boundaries_but_word_end_stays(self):
        # 重复词尾音节（位置 1 在边界 2 上）：边界 2 保持，5 后移
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("repeat", 1)), (2, 6)
        )
        # 重复词中音节：之后的边界都后移
        self.assertEqual(
            transform_boundaries((2, 5), 6, Edit("repeat", 0)), (3, 6)
        )


if __name__ == "__main__":
    unittest.main()
