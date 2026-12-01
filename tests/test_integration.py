"""端到端集成测试：混淆、漏读/重复、多模式组合、提前确认、配额
与编号决胜交错出现的合成场景。"""

import unittest

import _bootstrap  # noqa: F401

from auth_codebook import (
    Candidate,
    ConfusionMap,
    generate_codebook,
    replay_witness,
)

VOCAB = ["a", "b", "c", "d", "e", "f", "g", "h"]
GROUPS = [["a", "b"], ["c", "d"], ["e", "f"]]
MODES = {"word": "as_words", "pair": "pairs", "all": "whole"}
PAIRS = [("word", "word"), ("word", "pair"), ("pair", "all")]


def build_candidates():
    # 全部候选均为偶数音节，以兼容 pairs 模式。
    return [
        Candidate(0, ["ab", "cd"]),           # 节奏 (2,2)
        Candidate(1, ["ac"]),                 # (2,)
        Candidate(2, [["b"], ["d"], ["g", "h"]]),  # 节奏 (1,1,2)
        Candidate(3, ["gh"]),                 # (2,)
        Candidate(4, ["ba", "dc"]),           # (2,2)，与 0 高度近似
        Candidate(5, ["eg"]),                 # (2,)
        Candidate(6, [["e"], ["g"], ["h", "f"]]),  # (1,1,2)，前缀 [e,g]
        Candidate(7, ["fh"]),                 # (2,)
    ]


class TestInterleavedScenario(unittest.TestCase):
    def test_end_to_end_structural_properties(self):
        res = generate_codebook(
            build_candidates(),
            VOCAB,
            GROUPS,
            MODES,
            PAIRS,
            rhythm_quotas={(2, 2): 1},
        )
        # 1. 选中集合在冲突图上确实独立
        edge_set = set(res.conflicts)
        selected = set(res.selected)
        for i in selected:
            for j in selected:
                if i < j:
                    self.assertNotIn((i, j), edge_set)

        # 2. 配额满足
        counts = {}
        for i in res.selected:
            r = res.rhythm_of[i]
            counts[r] = counts.get(r, 0) + 1
        self.assertGreaterEqual(counts.get((2, 2), 0), 1)

        # 3. 选择与排除覆盖全部候选且不重不漏
        self.assertEqual(
            sorted(selected | {e.candidate_id for e in res.excluded}),
            list(range(8)),
        )
        self.assertTrue(
            selected.isdisjoint({e.candidate_id for e in res.excluded})
        )

        # 4. 冲突依据可重放，且两侧逐位类序列一致
        confusion = ConfusionMap(VOCAB, GROUPS)
        replays = res.replay(confusion)
        self.assertEqual(len(replays), len(res.conflicts))
        for r in replays:
            seq_a = [s["confusion_class"] for s in r["side_a"]["steps"]]
            seq_b = [s["confusion_class"] for s in r["side_b"]["steps"]]
            self.assertEqual(seq_a, seq_b)
            self.assertEqual(seq_a, r["matched_class_sequence"])

        # 5. 每条 conflict 类排除都带见证；见证类型合法
        for ex in res.excluded:
            self.assertIn(
                ex.reason,
                ("conflict", "quota_tradeoff", "infeasible_quota"),
            )
            if ex.reason == "conflict":
                self.assertIsNotNone(ex.witness)
                self.assertIn(
                    ex.witness.kind, ("full_full", "prefix_full")
                )
                single = replay_witness(ex.witness, confusion)
                self.assertEqual(
                    single["matched_class_sequence"],
                    list(ex.witness.matched_classes),
                )

    def test_deterministic_across_runs(self):
        kwargs = dict(
            vocabulary=VOCAB,
            confusable_groups=GROUPS,
            modes=MODES,
            allowed_pairs=PAIRS,
            rhythm_quotas={(2, 2): 1},
        )
        r1 = generate_codebook(build_candidates(), **kwargs)
        r2 = generate_codebook(list(reversed(build_candidates())), **kwargs)
        self.assertEqual(r1.selected, r2.selected)
        self.assertEqual(
            [e.candidate_id for e in r1.excluded],
            [e.candidate_id for e in r2.excluded],
        )
        self.assertEqual(r1.conflicts, r2.conflicts)

    def test_cross_mode_combination_only(self):
        # 同一条 6 音节序列，词长 (1,5) 与 (3,3)：
        # word-word 下边界始终不同；word(朗读)->all(听者) 下
        # 听者按 whole 切词，边界均为 ()，产生 full_full 冲突。
        seq = ["a", "c", "e", "b", "d", "g"]
        cands = [
            Candidate(0, [["a"], ["c", "e", "b", "d", "g"]]),
            Candidate(1, [["a", "c", "e"], ["b", "d", "g"]]),
        ]
        safe = generate_codebook(
            cands, VOCAB, GROUPS,
            {"word": "as_words"}, [("word", "word")],
        )
        self.assertEqual(safe.conflicts, [])

        cross = generate_codebook(
            cands, VOCAB, GROUPS,
            {"word": "as_words", "all": "whole"},
            [("word", "all")],
        )
        self.assertEqual(len(cross.conflicts), 1)
        w = cross.witnesses[(0, 1)]
        self.assertEqual(w.reader_mode, "word")
        self.assertEqual(w.listener_mode, "all")
        self.assertEqual(w.kind, "full_full")

    def test_prefix_confirmation_appears_in_replay(self):
        # 候选 6 的前两段 [e,g] 与候选 5 完整短语 [e,g] 相同
        res = generate_codebook(
            build_candidates(), VOCAB, GROUPS, MODES, PAIRS,
        )
        kinds = {
            (a, b): w.kind for (a, b), w in res.witnesses.items()
        }
        self.assertIn((5, 6), kinds)
        confusion = ConfusionMap(VOCAB, GROUPS)
        w = res.witnesses[(5, 6)]
        replay = replay_witness(w, confusion)
        if w.kind == "prefix_full":
            self.assertEqual(
                tuple(replay["matched_class_sequence"]),
                tuple(confusion.class_ids_of(["e", "g"])),
            )

    def test_infeasible_combined_quota_is_reported(self):
        # 该冲突图上不存在同时满足「(2,) 至少 2 条且 (1,1,2) 至少 1 条」
        # 的独立集：每条与两条 (1,1,2) 候选都不相邻的 (2,) 候选只有 3 号，
        # 而 3 号与其余 (2,) 候选两两冲突。
        res = generate_codebook(
            build_candidates(),
            VOCAB,
            GROUPS,
            MODES,
            PAIRS,
            rhythm_quotas={(2,): 2, (1, 1, 2): 1},
        )
        self.assertFalse(res.feasible)
        self.assertTrue(res.quota_shortfall)
        # 仍返回最大独立集，且排除依据标记为 infeasible_quota
        self.assertTrue(all(
            e.reason == "infeasible_quota" for e in res.excluded
        ))

    def test_single_candidate_is_always_selected(self):
        res = generate_codebook(
            [Candidate(9, ["ab"])],
            VOCAB, GROUPS,
            {"word": "as_words"}, [("word", "word")],
        )
        self.assertEqual(res.selected, (9,))
        self.assertEqual(res.excluded, ())
        self.assertEqual(res.conflicts, [])


if __name__ == "__main__":
    unittest.main()
