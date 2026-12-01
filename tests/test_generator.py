import unittest

import _bootstrap  # noqa: F401

from auth_codebook import (
    Candidate,
    ConfusionMap,
    generate_codebook,
    replay_witness,
)


def cm_basic():
    return ConfusionMap(
        ["a", "b", "c", "d", "e", "f"], [["a", "b"], ["c", "d"]]
    )


MODES = {"plain": "as_words", "pairs": "pairs", "whole": "whole"}


class TestGenerateCodebook(unittest.TestCase):
    def test_all_distinct_selects_everyone(self):
        cands = [
            Candidate(0, ["ab", "cd"]),
            Candidate(1, ["ef", "ac"]),
            Candidate(2, ["fa", "be"]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"], ["c", "d"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(res.selected, (0, 1, 2))
        self.assertEqual(res.excluded, ())
        self.assertTrue(res.feasible)

    def test_confusable_pair_excludes_higher_id(self):
        # 0: a c ；1: b c —— 精确听感类元组相同，冲突
        cands = [
            Candidate(0, ["ac"]),
            Candidate(1, ["bc"]),
            Candidate(2, ["ef"]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"], ["c", "d"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(res.selected, (0, 2))
        self.assertEqual(len(res.excluded), 1)
        ex = res.excluded[0]
        self.assertEqual(ex.candidate_id, 1)
        self.assertEqual(ex.reason, "conflict")
        self.assertEqual(ex.conflict_with, 0)
        self.assertIsNotNone(ex.witness)
        self.assertEqual(ex.witness.kind, "full_full")

    def test_prefix_danger_excludes(self):
        # 0: a|b|cd（(1,1,2)），前两段 [a,b]
        # 1: ab（(2,)）—— 0 的前缀精确听感 == 1 的完整听感
        cands = [
            Candidate(0, ["a", "b", "cd"]),
            Candidate(1, ["ab"]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"], ["c", "d"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(len(res.selected), 1)
        self.assertEqual(res.selected, (0,))  # 编号小者留
        ex = res.excluded[0]
        self.assertEqual(ex.reason, "conflict")
        self.assertEqual(ex.witness.kind, "prefix_full")
        self.assertEqual(ex.witness.prefix_side, "a")

    def test_rhythm_quota_keeps_minimum_per_class(self):
        # 两个节奏类各两条；两对分别使用互不相交的音节集合，
        # 使冲突恰好只出现在同节奏类内部：
        #   (2,)  ：0=[a,c]，1=[b,c]（a/b 听混）-> 冲突
        #   (1,1) ：2=[e|f]，3=[f|e] -> 各自漏读一次可撞同一单类 -> 冲突
        cands = [
            Candidate(0, ["ac"]),
            Candidate(1, ["bc"]),
            Candidate(2, [["e"], ["f"]]),
            Candidate(3, [["f"], ["e"]]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"], ["c", "d"]],
            {"plain": "as_words"},
            [("plain", "plain")],
            rhythm_quotas={(2,): 1, (1, 1): 1},
        )
        self.assertTrue(res.feasible)
        self.assertEqual(len(res.selected), 2)
        selected_rhythms = [res.rhythm_of[i] for i in res.selected]
        self.assertIn((2,), selected_rhythms)
        self.assertIn((1, 1), selected_rhythms)
        # 每对冲突保留编号小者
        self.assertEqual(set(res.selected), {0, 2})
        reasons = {e.candidate_id: e.reason for e in res.excluded}
        self.assertEqual(reasons[1], "quota_tradeoff")
        self.assertEqual(reasons[3], "quota_tradeoff")

    def test_infeasible_quota_is_flagged(self):
        # 同节奏 (2,) 的 0、1 冲突，却要求该节奏保留 2 条
        cands = [Candidate(0, ["ac"]), Candidate(1, ["bc"])]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"]],
            {"plain": "as_words"},
            [("plain", "plain")],
            rhythm_quotas={(2,): 2},
        )
        self.assertFalse(res.feasible)
        self.assertEqual(res.quota_shortfall, {(2,): 1})
        self.assertEqual(len(res.selected), 1)
        self.assertTrue(
            all(e.reason == "infeasible_quota" for e in res.excluded)
        )

    def test_tie_break_prefers_smaller_ids(self):
        # 三角形冲突 0-1-2，最大独立集大小 1，字典序最小选 0
        cands = [
            Candidate(0, ["ac"]),
            Candidate(1, ["bc"]),   # 与 0 冲突
            Candidate(2, ["ad"]),   # 与 0? a.. vs a.. 类元组 (a,c)/(a,d)
        ]
        # 显式制造 0-2 冲突：2 = a c 重复变体不便；直接用同串不同 id
        cands = [
            Candidate(0, ["ac"]),
            Candidate(1, ["bc"]),  # 与 0 冲突
            Candidate(2, [["a"], ["c"]]),  # 类元组与 0 相同，边界不同
        ]
        # (2,) 边界 () vs (1,1) 边界 (1,) -> 0/2 不冲突；
        # 要三角形，令 2 也为 (2,) 同串
        cands = [
            Candidate(0, ["ac"]),
            Candidate(1, ["bc"]),
            Candidate(2, ["ac"]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        # 0 与 1、0 与 2、1 与 2 全部两两冲突
        self.assertEqual(len(res.conflicts), 3)
        self.assertEqual(res.selected, (0,))

    def test_non_contiguous_ids_sorted_by_id(self):
        cands = [
            Candidate(42, ["ac"]),
            Candidate(7, ["bc"]),
        ]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(res.selected, (7,))
        self.assertEqual(res.excluded[0].candidate_id, 42)

    def test_mode_pairs_restrict_conflicts(self):
        # 同一条 6 音节序列：候选 0 词长 (1,5) -> as_words 边界 (1,)；
        # 候选 1 词长 (3,3) -> as_words 边界 (3,)。两边界间距 2，
        # 任何单次漏读/重复后仍不相同 -> as_words 下不冲突；
        # whole 下两者边界均为 () -> full_full 冲突。
        seq = ["a", "c", "e", "b", "d", "f"]
        cands = [
            Candidate(0, [["a"], ["c", "e", "b", "d", "f"]]),
            Candidate(1, [["a", "c", "e"], ["b", "d", "f"]]),
        ]
        groups = [["a", "b"], ["c", "d"]]
        res_whole = generate_codebook(
            cands,
            cm_basic().vocabulary,
            groups,
            {"whole": "whole"},
            [("whole", "whole")],
        )
        self.assertEqual(len(res_whole.conflicts), 1)
        res_aw = generate_codebook(
            cands,
            cm_basic().vocabulary,
            groups,
            {"aw": "as_words"},
            [("aw", "aw")],
        )
        self.assertEqual(res_aw.conflicts, [])
        self.assertEqual(len(res_aw.selected), 2)

    def test_eighteen_candidates_upper_bound(self):
        # 36 个两两独立的音节，18 条候选各占一对互不相交的音节，
        # 长度分层保证任何合法听感都不会跨候选共享。
        vocab = [f"s{i:02d}" for i in range(36)]
        cands = [
            Candidate(i, [[vocab[2 * i], vocab[2 * i + 1]]])
            for i in range(18)
        ]
        res = generate_codebook(
            cands,
            vocab,
            [],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(len(res.selected), 18)
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(i, ["ef"]) for i in range(19)],
                cm_basic().vocabulary,
                [["a", "b"]],
                {"plain": "as_words"},
                [("plain", "plain")],
            )

    def test_replay_end_to_end(self):
        cands = [Candidate(0, ["ac"]), Candidate(1, ["bc"])]
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        confusion = ConfusionMap(cm_basic().vocabulary, [["a", "b"]])
        replays = res.replay(confusion)
        self.assertEqual(len(replays), 1)
        r = replays[0]
        self.assertEqual(r["conflict_kind"], "full_full")
        self.assertEqual(
            [s["confusion_class"] for s in r["side_a"]["steps"]],
            [s["confusion_class"] for s in r["side_b"]["steps"]],
        )
        # 排除依据上的见证也可单独重放
        ex = res.excluded[0]
        single = replay_witness(ex.witness, confusion)
        self.assertEqual(single["candidate_a"], 0)

    def test_input_validation(self):
        vocab = cm_basic().vocabulary
        groups = [["a", "b"]]
        base_kwargs = dict(
            vocabulary=vocab,
            confusable_groups=groups,
            modes={"plain": "as_words"},
            allowed_pairs=[("plain", "plain")],
        )
        # 重复编号
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(0, ["ac"]), Candidate(0, ["ef"])], **base_kwargs
            )
        # 词表外音节
        with self.assertRaises(ValueError):
            generate_codebook([Candidate(0, ["zz"])], **base_kwargs)
        # 未声明模式
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(0, ["ac"])],
                vocabulary=vocab,
                confusable_groups=groups,
                modes={"plain": "as_words"},
                allowed_pairs=[("nope", "plain")],
            )
        # 空模式组合
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(0, ["ac"])],
                vocabulary=vocab,
                confusable_groups=groups,
                modes={"plain": "as_words"},
                allowed_pairs=[],
            )
        # 未知节奏配额
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(0, ["ac"])],
                rhythm_quotas={(9,): 1},
                **base_kwargs,
            )
        # 配额之和超候选数
        with self.assertRaises(ValueError):
            generate_codebook(
                [Candidate(0, ["ac"])],
                rhythm_quotas={(2,): 2},
                **base_kwargs,
            )

    def test_string_words_split_into_single_syllables(self):
        cands = [Candidate(0, ["ace"])]  # 一个词，三个音节
        res = generate_codebook(
            cands,
            cm_basic().vocabulary,
            [["a", "b"]],
            {"plain": "as_words"},
            [("plain", "plain")],
        )
        self.assertEqual(res.rhythm_of[0], (3,))
        self.assertEqual(res.selected, (0,))


if __name__ == "__main__":
    unittest.main()
