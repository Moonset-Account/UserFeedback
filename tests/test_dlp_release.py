"""dlp_release 的单元测试：题面故事 + 边界/交错 + 随机暴力交叉验证。"""

from __future__ import annotations

import random
import unittest

from dlp_release import (
    Alignment,
    Document,
    Mandatory,
    ReleaseRequest,
    evaluate,
    same_position_alignment,
)
from dlp_release.engine import (
    _brute_force_plan,
    _enumerate_segments,
    _expand_ranges,
    _search_plan,
)


def _story_document() -> Document:
    # 中文：她｜发言｜林岚｜确认；英文：Ms Lin｜spoke｜She｜confirmed。
    # 两版都在第 2 个词元后断句；Ms Lin 不可拆（作为不可拆短语整体存在）。
    return Document(
        tokens_a=("她", "发言", "林岚", "确认"),
        tokens_b=("Ms Lin", "spoke", "She", "confirmed"),
        breaks_after_a=frozenset({2}),
        breaks_after_b=frozenset({2}),
        phrases_a=(),
        phrases_b=(frozenset({1}),),
    )


def _story_alignments() -> tuple[Alignment, ...]:
    # 两套都按同位置配对并引用同位置中文来源；
    # 第二套额外把英文 1 回指到中文 3（提前点名）。
    first = same_position_alignment("cand-1", 4)
    second = same_position_alignment(
        "cand-2", 4, references=((1, 3),)
    )
    return (first, second)


def _story_request(authorized: tuple[tuple[int, int], ...]) -> ReleaseRequest:
    return ReleaseRequest(
        document=_story_document(),
        alignments=_story_alignments(),
        authorized_ranges=authorized,
        source_weights={1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0},
        mandatory=Mandatory(
            positions_a=frozenset({2, 4}),
            positions_b=frozenset({2, 4}),
        ),
    )


class StoryScenarioTest(unittest.TestCase):
    def test_initial_authorization_releases_mandatory_conclusions(self) -> None:
        # 只准公开来源 1、2、4，必须发布“发言”(2) 与“确认”(4)。
        decision = evaluate(_story_request(((1, 2), (4, 4))))
        self.assertTrue(decision.released, decision.reason)
        self.assertEqual(decision.intervals_a, ((2, 2), (4, 4)))
        self.assertEqual(decision.intervals_b, ((2, 2), (4, 4)))
        # 内审可将“提前点名”的拦截归因到来源 3。
        self.assertEqual(decision.unauthorized_sources, (3,))
        self.assertEqual(decision.retained_sources, frozenset({2, 4}))
        self.assertEqual(decision.retained_weight, 2.0)
        self.assertEqual(decision.segment_count, 2)

    def test_withdraw_source_four_rejects_whole_document(self) -> None:
        # 撤回来源 4：必留“确认”无法在任一解释下安全公开。
        decision = evaluate(_story_request(((1, 2),)))
        self.assertFalse(decision.released)
        self.assertEqual(decision.intervals_a, ())
        self.assertEqual(decision.intervals_b, ())
        self.assertEqual(decision.unauthorized_sources, (3, 4))
        self.assertEqual(decision.segment_count, 0)
        self.assertEqual(decision.retained_sources, frozenset())

    def test_early_naming_masks_first_english_token(self) -> None:
        # 即使没有必留约束，位置 1（被回指到未授权来源 3）与位置 3 必须遮盖。
        request = ReleaseRequest(
            document=_story_document(),
            alignments=_story_alignments(),
            authorized_ranges=((1, 2), (4, 4)),
            source_weights={},
            mandatory=Mandatory(frozenset(), frozenset()),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        # 断句点不允许 [2,4] 这类跨句段，只剩位置 2 和 4 两个安全段。
        self.assertEqual(decision.intervals_a, ((2, 2), (4, 4)))
        self.assertEqual(decision.intervals_b, ((2, 2), (4, 4)))
        self.assertEqual(decision.unauthorized_sources, (3,))


class BoundaryAndConstraintTest(unittest.TestCase):
    def _doc(self, size: int, breaks: frozenset[int],
             phrases: tuple[frozenset[int], ...] = ()) -> Document:
        return Document(
            tokens_a=tuple(f"a{i}" for i in range(1, size + 1)),
            tokens_b=tuple(f"b{i}" for i in range(1, size + 1)),
            breaks_after_a=breaks,
            breaks_after_b=breaks,
            phrases_a=phrases,
            phrases_b=phrases,
        )

    def test_empty_authorization_rejects_mandatory(self) -> None:
        doc = self._doc(2, frozenset())
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("only", 2),),
            authorized_ranges=(),
            source_weights={},
            mandatory=Mandatory(frozenset({1}), frozenset({1})),
        )
        decision = evaluate(request)
        self.assertFalse(decision.released)
        self.assertEqual(decision.unauthorized_sources, (1, 2))

    def test_full_authorization_single_interval_without_breaks(self) -> None:
        doc = self._doc(4, frozenset())
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("only", 4),),
            authorized_ranges=((1, 4),),
            source_weights={},
            mandatory=Mandatory(frozenset({1}), frozenset({1})),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        # 无断句且全部安全：并为一段，段数最少。
        self.assertEqual(decision.intervals_a, ((1, 4),))
        self.assertEqual(decision.intervals_b, ((1, 4),))
        self.assertEqual(decision.retained_sources, frozenset({1, 2, 3, 4}))
        self.assertEqual(decision.retained_weight, 4.0)

    def test_break_splits_interval(self) -> None:
        doc = self._doc(4, frozenset({2}))
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("only", 4),),
            authorized_ranges=((1, 4),),
            source_weights={},
            mandatory=Mandatory(frozenset({2, 3}), frozenset({2, 3})),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        self.assertEqual(decision.intervals_a, ((1, 2), (3, 4)))
        self.assertEqual(decision.segment_count, 2)

    def test_multi_token_phrase_cannot_be_split(self) -> None:
        # B 版前两个词元构成不可拆短语；位置 2 未授权，
        # 因此任何包含位置 1 的段都必须同时带上未授权的位置 2 -> 位置 1 不可放行。
        doc = Document(
            tokens_a=("a1", "a2", "a3"),
            tokens_b=("b1", "b2", "b3"),
            breaks_after_a=frozenset(),
            breaks_after_b=frozenset(),
            phrases_a=(),
            phrases_b=(frozenset({1, 2}),),
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("only", 3),),
            authorized_ranges=((1, 1), (3, 3)),
            source_weights={},
            mandatory=Mandatory(frozenset({3}), frozenset({3})),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        self.assertEqual(decision.intervals_a, ((3, 3),))
        self.assertEqual(decision.intervals_b, ((3, 3),))
        self.assertEqual(decision.unauthorized_sources, (2,))

    def test_cross_sentence_reference_blocks_target(self) -> None:
        # B1 跨句引用来源 3；即使来源 1 授权，B1 仍因来源 3 未授权而被遮盖。
        doc = self._doc(3, frozenset({2}))
        alignment = same_position_alignment("c", 3, references=((1, 3),))
        request = ReleaseRequest(
            document=doc,
            alignments=(alignment,),
            authorized_ranges=((1, 2),),
            source_weights={},
            mandatory=Mandatory(frozenset({1}), frozenset({1})),
        )
        decision = evaluate(request)
        self.assertFalse(decision.released)
        self.assertEqual(decision.unauthorized_sources, (3,))

    def test_conservative_union_across_candidates(self) -> None:
        # 同一配对在候选 1 安全、候选 2 被未授权引用污染：必须遮盖。
        doc = self._doc(3, frozenset())
        clean = same_position_alignment("clean", 3)
        polluted = same_position_alignment(
            "polluted", 3, references=((2, 3),)
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(clean, polluted),
            authorized_ranges=((1, 2),),
            source_weights={},
            mandatory=Mandatory(frozenset({2}), frozenset({2})),
        )
        decision = evaluate(request)
        self.assertFalse(decision.released)
        self.assertEqual(decision.unauthorized_sources, (3,))


class OptimizationTest(unittest.TestCase):
    def test_weight_beats_segment_count(self) -> None:
        # 位置 1、3 安全（权重不同），位置 2 被未授权来源污染。
        # 若只覆盖必留位置 3 则 1 段；但来源 1 权重高，方案应额外保留位置 1。
        doc = Document(
            tokens_a=tuple(f"a{i}" for i in range(1, 4)),
            tokens_b=tuple(f"b{i}" for i in range(1, 4)),
            breaks_after_a=frozenset(),
            breaks_after_b=frozenset(),
            phrases_a=(),
            phrases_b=(),
        )
        alignment = same_position_alignment(
            "c", 3, references=((2, 2),)
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(alignment,),
            authorized_ranges=((1, 1), (3, 3)),
            source_weights={1: 10.0, 3: 1.0},
            mandatory=Mandatory(frozenset({3}), frozenset({3})),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        self.assertEqual(decision.intervals_a, ((1, 1), (3, 3)))
        self.assertEqual(decision.retained_weight, 11.0)
        self.assertEqual(decision.segment_count, 2)

    def test_duplicate_source_weighted_once(self) -> None:
        # 两个段都只引用同一来源 1：总权重只计一次。
        alignment = Alignment(
            candidate_id="dup",
            pairs=((1, 1), (1, 2)),  # 注意：A1 在两个配对里出现，位置不同时构造
        )
        # 上面的构造 A 位置重复，不允许；改用引用让两个 B 词元共用来源 1。
        alignment = Alignment(
            candidate_id="dup",
            pairs=((1, 1), (2, 2)),
            references=((2, 1),),
        )
        doc = Document(
            tokens_a=("a1", "a2"),
            tokens_b=("b1", "b2"),
            breaks_after_a=frozenset(),
            breaks_after_b=frozenset(),
            phrases_a=(),
            phrases_b=(),
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(alignment,),
            authorized_ranges=((1, 1),),
            source_weights={1: 5.0},
            mandatory=Mandatory(frozenset(), frozenset()),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        self.assertEqual(decision.retained_sources, frozenset({1}))
        self.assertEqual(decision.retained_weight, 5.0)

    def test_min_segments_tie_breaker(self) -> None:
        # 安全位置被污染点隔开且存在断句：并列权重下选择段数最少的极大段方案。
        doc = Document(
            tokens_a=tuple(f"a{i}" for i in range(1, 5)),
            tokens_b=tuple(f"b{i}" for i in range(1, 5)),
            breaks_after_a=frozenset({2}),
            breaks_after_b=frozenset({2}),
            phrases_a=(),
            phrases_b=(),
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("c", 4),),
            authorized_ranges=((1, 1), (3, 4)),  # 位置 2 未授权
            source_weights={},
            mandatory=Mandatory(frozenset({1, 3}), frozenset({1, 3})),
        )
        decision = evaluate(request)
        self.assertTrue(decision.released)
        # 位置 3、4 在同一句且连续，必须合并为一段，而不是拆成两段。
        self.assertEqual(decision.intervals_a, ((1, 1), (3, 4)))
        self.assertEqual(decision.segment_count, 2)


class ValidationTest(unittest.TestCase):
    def test_out_of_range_authorization_raises(self) -> None:
        doc = Document(
            tokens_a=("a1",), tokens_b=("b1",),
            breaks_after_a=frozenset(), breaks_after_b=frozenset(),
            phrases_a=(), phrases_b=(),
        )
        request = ReleaseRequest(
            document=doc,
            alignments=(same_position_alignment("c", 1),),
            authorized_ranges=((1, 2),),
            source_weights={},
            mandatory=Mandatory(frozenset(), frozenset()),
        )
        with self.assertRaises(ValueError):
            evaluate(request)

    def test_duplicate_pair_position_raises(self) -> None:
        doc = Document(
            tokens_a=("a1", "a2"), tokens_b=("b1", "b2"),
            breaks_after_a=frozenset(), breaks_after_b=frozenset(),
            phrases_a=(), phrases_b=(),
        )
        bad = Alignment("bad", pairs=((1, 1), (1, 2)))
        request = ReleaseRequest(
            document=doc,
            alignments=(bad,),
            authorized_ranges=((1, 2),),
            source_weights={},
            mandatory=Mandatory(frozenset(), frozenset()),
        )
        with self.assertRaises(ValueError):
            evaluate(request)

    def test_expand_ranges(self) -> None:
        self.assertEqual(_expand_ranges(((1, 2), (4, 4)), 4), frozenset({1, 2, 4}))
        with self.assertRaises(ValueError):
            _expand_ranges(((2, 1),), 4)


class BruteForceCrossCheckTest(unittest.TestCase):
    """小规模随机合成数据：主规划器与暴力子集枚举必须给出同序结论。"""

    @staticmethod
    def _random_instance(rng: random.Random) -> ReleaseRequest:
        size = rng.randint(2, 5)
        breaks = frozenset(rng.sample(range(1, size), rng.randint(0, size - 1)))
        phrases: list[frozenset[int]] = []
        for start in range(1, size + 1):
            if rng.random() < 0.25 and start < size:
                length = rng.randint(2, min(3, size - start + 1))
                phrases.append(frozenset(range(start, start + length)))
        doc = Document(
            tokens_a=tuple(f"a{i}" for i in range(1, size + 1)),
            tokens_b=tuple(f"b{i}" for i in range(1, size + 1)),
            breaks_after_a=breaks,
            breaks_after_b=breaks,
            phrases_a=tuple(phrases),
            phrases_b=tuple(phrases),
        )
        alignments: list[Alignment] = []
        for cid in range(rng.randint(1, 3)):
            pairs = tuple((i, i) for i in range(1, size + 1))
            refs = tuple(
                (rng.randint(1, size), rng.randint(1, size))
                for _ in range(rng.randint(0, size))
            )
            alignments.append(Alignment(f"c{cid}", pairs, refs))
        authorized_positions = frozenset(
            p for p in range(1, size + 1) if rng.random() < 0.7
        )
        ranges = tuple(
            (p, p) for p in sorted(authorized_positions)
        )
        weights = {p: rng.choice((1.0, 2.0, 5.0, 0.5))
                   for p in range(1, size + 1)}
        mandatory = frozenset(rng.sample(range(1, size + 1),
                                         rng.randint(0, min(2, size))))
        return ReleaseRequest(
            document=doc,
            alignments=tuple(alignments),
            authorized_ranges=ranges,
            source_weights=weights,
            mandatory=Mandatory(mandatory, mandatory),
        )

    def test_search_matches_brute_force_on_synthetic_data(self) -> None:
        rng = random.Random(20261203)
        for trial in range(120):
            request = self._random_instance(rng)
            authorized = _expand_ranges(request.authorized_ranges,
                                        request.document.size_a)
            segments, _ = _enumerate_segments(
                request.document, request.alignments, authorized
            )
            weights = dict(request.source_weights)
            ma = sum(1 << (p - 1) for p in request.mandatory.positions_a)
            mb = sum(1 << (p - 1) for p in request.mandatory.positions_b)
            # 段枚举规模保持在暴力可承受范围内。
            self.assertLessEqual(len(segments), 20, f"trial {trial}")
            got = _search_plan(segments, ma, mb, weights,
                               sum(weights.get(s, 1.0)
                                   for seg in segments for s in seg.sources))
            want = _brute_force_plan(segments, ma, mb, weights)
            if want is None:
                self.assertIsNone(got, f"trial {trial}")
                continue
            self.assertIsNotNone(got, f"trial {trial}")

            def summarize(plans: tuple[list, ...]) -> set:
                return {
                    (
                        round(sum(weights.get(s, 1.0)
                                  for s in frozenset().union(
                                      *(seg.sources for seg in plan))), 6),
                        len(plan),
                    )
                    for plan in plans
                }

            self.assertEqual(summarize(got), summarize(want),
                             f"trial {trial} 权重/段数结论不一致")
            # evaluate 的端到端结论必须可行且达到同样的最优分数。
            decision = evaluate(request)
            if want:
                optimal_weight, optimal_count = next(iter(summarize(want)))
                self.assertTrue(decision.released, f"trial {trial}")
                self.assertAlmostEqual(decision.retained_weight,
                                       optimal_weight, places=6)
                self.assertEqual(decision.segment_count, optimal_count)
            else:
                self.assertFalse(decision.released, f"trial {trial}")


if __name__ == "__main__":
    unittest.main()
