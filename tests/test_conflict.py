import unittest

import _bootstrap  # noqa: F401

from auth_codebook.conflict import (
    ConflictWitness,
    _Prepared,
    build_conflict_graph,
    replay_witness,
)
from auth_codebook.perception import (
    ConfusionMap,
    legal_perceptions,
    transform_boundaries,
)
from auth_codebook.segmentation import (
    cumulative_boundaries,
    prefix_cutoff,
)


def make_prepared(index, cand_id, syllables, own_lengths, modes, confusion):
    """构造与 generate_codebook 相同结构的 _Prepared。"""
    total = len(syllables)
    percs = legal_perceptions(syllables, confusion)
    mode_segments = {}
    prefix_perceptions = {}
    for name, policy in modes.items():
        from auth_codebook.segmentation import segment_candidate

        lengths = segment_candidate(total, own_lengths, policy)
        bounds = cumulative_boundaries(lengths)
        mode_segments[name] = (lengths, bounds, total)
        cutoff = prefix_cutoff(bounds, total, 2)
        if cutoff == total:
            continue
        base = tuple(b for b in bounds if b < cutoff)
        prefix_perceptions[name] = [
            (p, transform_boundaries(base, cutoff, p.edit))
            for p in legal_perceptions(syllables[:cutoff], confusion)
        ]
    return _Prepared(
        index=index,
        candidate_id=cand_id,
        syllables=tuple(syllables),
        own_lengths=tuple(own_lengths),
        rhythm=tuple(own_lengths),
        perceptions=percs,
        mode_segments=mode_segments,
        prefix_perceptions=prefix_perceptions,
    )


class TestFullFullConflict(unittest.TestCase):
    def setUp(self):
        self.cm = ConfusionMap(["a", "b", "c", "d"], [["a", "b"]])
        self.modes = {"plain": "as_words"}

    def test_confusable_full_phrases_conflict(self):
        p = make_prepared(0, 10, ["a", "c"], (2,), self.modes, self.cm)
        q = make_prepared(1, 11, ["b", "c"], (2,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        w = g.witnesses[(0, 1)]
        self.assertEqual(w.kind, "full_full")
        self.assertIsNone(w.prefix_side)
        self.assertEqual(w.perception_a.edit.kind, "exact")

    def test_distinct_phrases_sharing_no_perception_are_safe(self):
        # 长度分层 + 无共享类元组：P=[a,b,c]（3 音节），Q=[c,d]（2 音节）。
        # P 漏读首音节得到 [b,c] 而非 [c,d]，逐一核对后两侧听感无交集。
        wide = ConfusionMap(["a", "b", "c", "d"])
        p = make_prepared(0, 10, ["a", "b", "c"], (3,), self.modes, wide)
        q = make_prepared(1, 11, ["c", "d"], (2,), self.modes, wide)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [])

    def test_reversed_order_can_collide_through_one_skip_each(self):
        # [a,c] 与 [c,a]：各自漏读一个音节后可得到同一单类听感。
        p = make_prepared(0, 10, ["a", "c"], (2,), self.modes, self.cm)
        q = make_prepared(1, 11, ["c", "a"], (2,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        w = g.witnesses[(0, 1)]
        self.assertEqual(w.kind, "full_full")
        self.assertEqual(len(w.matched_classes), 1)

    def test_one_edit_equivalence_conflicts(self):
        # x = [a, c, d]；y = [c, d]，y 的精确听感 == x 漏读首音节
        x = make_prepared(0, 1, ["a", "c", "d"], (3,), self.modes, self.cm)
        y = make_prepared(1, 2, ["c", "d"], (2,), self.modes, self.cm)
        g = build_conflict_graph([x, y], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        w = g.witnesses[(0, 1)]
        self.assertEqual(w.matched_classes, tuple(self.cm.class_ids_of(["c", "d"])))
        edits = {w.perception_a.edit.kind, w.perception_b.edit.kind}
        self.assertIn("skip", edits)

    def test_repeat_equivalence_conflicts(self):
        # x = [c]，重复后 [c,c]；y = [c,c]。
        # 编辑最少优先的首个见证是长度 1 的 (c)（x 精确 / y 漏读），
        # 但 (c,c) 这条 repeat-vs-exact 听感同样存在并参与冲突判定。
        x = make_prepared(0, 1, ["c"], (1,), self.modes, self.cm)
        y = make_prepared(1, 2, ["c", "c"], (2,), self.modes, self.cm)
        g = build_conflict_graph([x, y], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        cc = tuple(self.cm.class_ids_of(["c", "c"]))
        x_classes = {p.classes: p for p in x.perceptions}
        y_classes = {p.classes: p for p in y.perceptions}
        self.assertIn(cc, x_classes)
        self.assertIn(cc, y_classes)
        self.assertEqual(x_classes[cc].edit.kind, "repeat")
        self.assertEqual(y_classes[cc].edit.kind, "exact")


class TestPrefixFullConflict(unittest.TestCase):
    def setUp(self):
        # 所有音节独立，避免意外的类合并
        self.cm = ConfusionMap(["a", "b", "c", "d", "e"])
        self.modes = {"plain": "as_words"}

    def test_prefix_can_be_mistaken_for_full_phrase(self):
        # P: a b | c d（词长 (2,2)，前两段即整句，不会产生 prefix_full）
        # 需要 >=3 段：P: a|b|c d（词长 (1,1,2)），前两段前缀 [a,b]
        # Q: [a,b] 整句 —— P 的前缀精确听感 == Q 的完整听感
        p = make_prepared(
            0, 1, ["a", "b", "c", "d"], (1, 1, 2), self.modes, self.cm
        )
        q = make_prepared(1, 2, ["a", "b"], (2,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        w = g.witnesses[(0, 1)]
        self.assertEqual(w.kind, "prefix_full")
        self.assertEqual(w.prefix_side, "a")
        self.assertEqual(
            w.matched_classes, tuple(self.cm.class_ids_of(["a", "b"]))
        )
        # P 前两段是两个单音节词，前缀听感边界 (1,)；
        # Q 只有一个词，完整听感边界 ()。边界仅用于重放，不参与
        # prefix_full 判定（类元组相同即可能提前确认）。
        self.assertEqual(w.boundaries_a, (1,))
        self.assertEqual(w.boundaries_b, ())

    def test_safe_extra_syllable_avoids_prefix_conflict(self):
        # P: a|b|c（(1,1,1)），前两段前缀 [a,b]；Q: [c,d]
        # 长度分层使双方所有合法听感类元组均不相同 -> 安全
        p = make_prepared(
            0, 1, ["a", "b", "c"], (1, 1, 1), self.modes, self.cm
        )
        q = make_prepared(1, 2, ["c", "d"], (2,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [])

    def test_reverse_direction_prefix_full(self):
        # 第二条候选更长，它的前缀撞上第一条完整短语
        q = make_prepared(
            0, 1, ["a", "b"], (2,), self.modes, self.cm
        )
        p = make_prepared(
            1, 2, ["a", "b", "c", "d"], (1, 1, 2), self.modes, self.cm
        )
        g = build_conflict_graph([q, p], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        w = g.witnesses[(0, 1)]
        self.assertEqual(w.kind, "prefix_full")
        self.assertEqual(w.prefix_side, "b")

    def test_prefix_with_edit_still_conflicts(self):
        # P: a|b|c（(1,1,1)），前缀 [a,b]；Q: [b]
        # P 漏读位置 0 -> [b]，与 Q 精确相同
        p = make_prepared(
            0, 1, ["a", "b", "c"], (1, 1, 1), self.modes, self.cm
        )
        q = make_prepared(1, 2, ["b"], (1,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        kinds = {g.witnesses[(0, 1)].kind}
        self.assertIn("prefix_full", kinds)


class TestModesAndBoundaries(unittest.TestCase):
    def setUp(self):
        self.cm = ConfusionMap(
            ["a", "b", "c", "d", "e", "f"],
            [["a", "b"], ["c", "d"]],
        )

    def test_listener_mode_boundary_mismatch_blocks_full_full(self):
        # 完全相同的 6 音节序列，但两条候选自身词长不同：
        # P 词长 (1,5) -> as_words 边界 (1,)
        # Q 词长 (3,3) -> as_words 边界 (3,)
        # 逐一验证：任何同位置漏读之后两者边界仍不相同，故 as_words 下
        # 无 full_full 冲突；prefix_full 也不适用（前两段即整句）。
        seq = ["a", "c", "e", "b", "d", "f"]
        modes_aw = {"aw": "as_words"}
        p = make_prepared(0, 1, seq, (1, 5), modes_aw, self.cm)
        q = make_prepared(1, 2, seq, (3, 3), modes_aw, self.cm)
        g = build_conflict_graph([p, q], [("aw", "aw")])
        self.assertEqual(g.all_pairs, [])

        # whole 模式下两者边界均为 ()，边界相容 -> full_full 冲突
        modes_whole = {"whole": "whole"}
        pw = make_prepared(0, 1, seq, (1, 5), modes_whole, self.cm)
        qw = make_prepared(1, 2, seq, (3, 3), modes_whole, self.cm)
        g_whole = build_conflict_graph([pw, qw], [("whole", "whole")])
        self.assertEqual(g_whole.all_pairs, [(0, 1)])
        self.assertEqual(
            g_whole.witnesses[(0, 1)].kind, "full_full"
        )

    def test_only_allowed_pairs_are_considered(self):
        modes = {"r1": "as_words", "r2": "whole"}
        p = make_prepared(0, 1, ["a", "c"], (1, 1), modes, self.cm)
        q = make_prepared(1, 2, ["b", "c"], (1, 1), modes, self.cm)
        # 只允许 (r2, r2)：whole 下边界均为 ()，听感类相同仍冲突
        g = build_conflict_graph([p, q], [("r2", "r2")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        # 完全不允许任何组合 -> 无冲突（构造空组合由生成器校验，
        # 这里直接测图构建器行为）
        g_empty = build_conflict_graph([p, q], [])
        self.assertEqual(g_empty.all_pairs, [])

    def test_reader_mode_governs_prefix_cutoff(self):
        # 模式 pa=pairs（前两段=4 音节=整句，无 prefix 风险）
        # 模式 aw=as_words，词长 (1,1,2)，前两段=[a,b]
        modes = {"pa": "pairs", "aw": "as_words"}
        p = make_prepared(
            0, 1, ["a", "b", "c", "d"], (1, 1, 2), modes, self.cm
        )
        q = make_prepared(1, 2, ["a", "b"], (2,), modes, self.cm)
        # 朗读端 pa：P 的前缀即整句，只剩 full_full（长度不同不成立）-> 安全
        g_pa = build_conflict_graph([p, q], [("pa", "aw")])
        self.assertEqual(g_pa.all_pairs, [])
        # 朗读端 aw：前缀 [a,b] 撞上 Q -> prefix_full
        g_aw = build_conflict_graph([p, q], [("aw", "aw")])
        self.assertEqual(g_aw.all_pairs, [(0, 1)])
        self.assertEqual(
            g_aw.witnesses[(0, 1)].kind, "prefix_full"
        )


class TestEmptyPerceptionAndSingleSyllable(unittest.TestCase):
    def setUp(self):
        self.cm = ConfusionMap(["a", "b", "c"], [["a", "b"]])
        self.modes = {"plain": "as_words"}

    def test_silence_does_not_create_conflict(self):
        # 两个独立类的单音节候选，漏读后都为空听感，但沉默不可确认短语
        p = make_prepared(0, 1, ["a"], (1,), self.modes, self.cm)
        q = make_prepared(1, 2, ["c"], (1,), self.modes, self.cm)
        # 枚举层确实包含空听感
        self.assertIn((), [x.classes for x in p.perceptions])
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [])

    def test_confusable_single_syllables_still_conflict(self):
        p = make_prepared(0, 1, ["a"], (1,), self.modes, self.cm)
        q = make_prepared(1, 2, ["b"], (1,), self.modes, self.cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        self.assertEqual(g.all_pairs, [(0, 1)])
        self.assertEqual(g.witnesses[(0, 1)].kind, "full_full")


class TestReplay(unittest.TestCase):
    def test_replay_is_stepwise_and_self_contained(self):
        cm = ConfusionMap(["a", "b", "c"], [["a", "b"]])
        modes = {"plain": "as_words"}
        p = make_prepared(0, 10, ["a", "c"], (2,), modes, cm)
        q = make_prepared(1, 11, ["b", "c"], (2,), modes, cm)
        g = build_conflict_graph([p, q], [("plain", "plain")])
        w = g.witnesses[(0, 1)]
        replay = replay_witness(w, cm)

        self.assertEqual(replay["candidate_a"], 10)
        self.assertEqual(replay["candidate_b"], 11)
        self.assertEqual(replay["conflict_kind"], "full_full")
        for side in ("side_a", "side_b"):
            self.assertEqual(len(replay[side]["steps"]), 2)
            step0 = replay[side]["steps"][0]
            self.assertIn(
                step0["heard_syllable"], ["a", "b"]
            )
            self.assertEqual(
                step0["class_members"], ["a", "b"]
            )
        # 两侧逐位类序列一致
        self.assertEqual(
            [s["confusion_class"] for s in replay["side_a"]["steps"]],
            [s["confusion_class"] for s in replay["side_b"]["steps"]],
        )
        self.assertIsInstance(replay["explanation"], str)


if __name__ == "__main__":
    unittest.main()
