"""装订复核模块的合成数据功能测试（纯本地、离线）。

覆盖：
- 正常场景：确定性端扩张、拓扑序约束、显式页集合模式；
- 边界：单页、12 页上限、空批次（规模持平）、未叠放页、未知孔标；
- 交错：左右两端交替扩张、两端均可时的多解释枚举；
- 歧义：必然同批页对、歧义页对与两份对照重放；
- 反例：观测矛盾、规模不可达、端规则违反、先后约束不可满足、输入校验；
- 枚举上限触顶时的非穷尽标记。
"""

import unittest

from binding_review import (
    Case,
    InsertSide,
    MarkStatus,
    Operation,
    solve,
)

P = MarkStatus.PRESENT
A = MarkStatus.ABSENT
U = MarkStatus.UNKNOWN
L = InsertSide.LEFT
R = InsertSide.RIGHT
E = InsertSide.EITHER


def op(mark, side, stack_size=None, pages=None):
    if pages is not None:
        return Operation(mark=mark, side=side, pages=frozenset(pages))
    return Operation(mark=mark, side=side, stack_size=stack_size)


def obs(mapping):
    """mapping: page -> {mark: status}；缺省孔标视为 UNKNOWN。"""
    return mapping


class DeterministicRightGrowthTest(unittest.TestCase):
    """两工序、仅右端、页序先后 → 唯一解释。"""

    def setUp(self):
        self.case = Case(
            pages=("p1", "p2", "p3", "p4"),
            operations=(op("M1", R, 2), op("M2", R, 4)),
            observations=obs({
                "p1": {"M1": P, "M2": P},
                "p2": {"M1": P, "M2": P},
                "p3": {"M1": A, "M2": P},
                "p4": {"M1": A, "M2": P},
            }),
            precedence=(("p1", "p2"), ("p3", "p4")),
        )
        self.result = solve(self.case)

    def test_unique_interpretation(self):
        self.assertTrue(self.result.feasible)
        self.assertTrue(self.result.exhaustive)
        self.assertEqual(len(self.result.interpretations), 1)
        interp = self.result.interpretations[0]
        self.assertEqual(interp.final_order, ("p1", "p2", "p3", "p4"))
        self.assertEqual(interp.entry_step["p1"], 0)
        self.assertEqual(interp.entry_step["p2"], 0)
        self.assertEqual(interp.entry_step["p3"], 1)
        self.assertEqual(interp.entry_step["p4"], 1)
        self.assertEqual(interp.entry_side["p3"], R)
        self.assertEqual(interp.entry_side["p4"], R)

    def test_segments_are_nested_contiguous(self):
        interp = self.result.interpretations[0]
        self.assertEqual(interp.segments[0], frozenset({"p1", "p2"}))
        self.assertEqual(interp.segments[1], frozenset(
            {"p1", "p2", "p3", "p4"}))
        positions = {p: i for i, p in enumerate(interp.final_order)}
        for members in interp.segments:
            idx = sorted(positions[p] for p in members)
            self.assertEqual(idx, list(range(idx[0], idx[-1] + 1)))

    def test_necessary_pairs(self):
        self.assertEqual(
            self.result.necessary_same_entry_batch,
            frozenset({("p1", "p2"), ("p3", "p4")}),
        )
        self.assertEqual(
            self.result.necessary_co_punched,
            frozenset({
                ("p1", "p2"), ("p1", "p3"), ("p1", "p4"),
                ("p2", "p3"), ("p2", "p4"), ("p3", "p4"),
            }),
        )
        self.assertEqual(self.result.ambiguous_pairs, frozenset())
        self.assertEqual(self.result.pair_replays, {})

    def test_replay_records(self):
        replay = self.result.interpretations[0].replay
        text = replay.render_text()
        self.assertIn("最终页序", text)
        step0, step1 = replay.steps
        self.assertIsNone(step0.side_used)
        self.assertEqual(step0.segment, ("p1", "p2"))
        self.assertEqual(step0.inserted_batch, ("p1", "p2"))
        self.assertEqual(step1.side_used, R)
        self.assertEqual(step1.inserted_batch, ("p3", "p4"))
        self.assertEqual(
            step1.segment, ("p1", "p2", "p3", "p4"))


class UnknownMarkAmbiguityTest(unittest.TestCase):
    """破损未知孔标导致入批歧义：12 种入批解释 + 全页对对照重放。"""

    def setUp(self):
        # 4 页、规模 2→3、所有孔标均未知：
        # 未叠放页 4 选 1，初始批 2 页在剩余 3 页中选，共 4·C(3,2)=12 个分配。
        pages = ("a", "b", "c", "d")
        self.case = Case(
            pages=pages,
            operations=(op("M1", E, 2), op("M2", E, 3)),
            observations=obs({
                p: {"M1": U, "M2": U} for p in pages
            }),
        )
        self.result = solve(self.case)

    def test_distinct_orders_and_entry_variants(self):
        from binding_review.solver import _entries_from_sizes

        self.assertTrue(self.result.feasible)
        self.assertTrue(self.result.exhaustive)
        # 入批分配层面：未叠放页 4 选 1、初始批在剩余 3 页中选 2，共 12 个
        entries, exhaustive = _entries_from_sizes(self.case, 100_000)
        self.assertTrue(exhaustive)
        self.assertEqual(len(entries), 12)
        # 解释 = 最终页序 + 工序记录：不同入批分配即使产生同一页序也分别保留
        entry_keys = {
            tuple(sorted(
                (p, e) for p, e in interp.entry_step.items()
            ))
            for interp in self.result.interpretations
        }
        self.assertEqual(len(entry_keys), 12)
        # 每个入批分配有 8 种页序（未叠放页左/右 × 新批左/右 × 初始批 2!）
        self.assertEqual(len(self.result.interpretations), 96)
        distinct_orders = {
            interp.final_order for interp in self.result.interpretations
        }
        self.assertEqual(len(distinct_orders), 24)
        for interp in self.result.interpretations:
            punched = [
                p for p, e in interp.entry_step.items() if e is not None
            ]
            never = [
                p for p, e in interp.entry_step.items() if e is None
            ]
            self.assertEqual(len(punched), 3)
            self.assertEqual(len(never), 1)
            self.assertEqual(
                sorted(
                    e for e in interp.entry_step.values()
                    if e is not None
                ),
                [0, 0, 1],
            )

    def test_relations_and_ambiguous_pairs(self):
        # 初始批两页同入批，但具体哪两页随解释变化 → 无必然同入批对
        self.assertEqual(
            self.result.necessary_same_entry_batch, frozenset())
        # 任意页对都存在“其中一页未叠放”的解释 → 无必然共同打孔对
        self.assertEqual(
            self.result.necessary_co_punched, frozenset())
        all_pairs = frozenset({
            ("a", "b"), ("a", "c"), ("a", "d"),
            ("b", "c"), ("b", "d"), ("c", "d"),
        })
        self.assertEqual(self.result.ambiguous_pairs, all_pairs)

    def test_pair_replays_contrast_and_carry_orders(self):
        for pair in (("a", "b"), ("a", "c"), ("a", "d"),
                     ("b", "c"), ("b", "d"), ("c", "d")):
            self.assertIn(pair, self.result.pair_replays)
            positive, negative = self.result.pair_replays[pair]
            self.assertNotEqual(
                positive.final_order, negative.final_order)
            # 正向重放：两页都在某个打孔段内
            all_segments_pos = [
                set(st.segment) for st in positive.steps
            ]
            self.assertTrue(
                any(set(pair) <= seg for seg in all_segments_pos))
            # 对照重放：其中一页为未叠放页，两页从未同段
            never_pages = {
                p for p, e in negative.entry_step.items() if e is None
            }
            self.assertTrue(set(pair) & never_pages)
            for st in negative.steps:
                self.assertFalse(set(pair) <= set(st.segment))

    def test_all_interpretations_satisfy_observation_rules(self):
        # 全未知观测下任何入段/段外组合都不与观测冲突；
        # 额外用一组带确定观测的实例验证观测规则被严格执行。
        for interp in self.result.interpretations:
            for page in self.case.pages:
                for t, operation in enumerate(self.case.operations):
                    status = self.case.status_of(page, operation.mark)
                    inside = page in interp.segments[t]
                    if status is P:
                        self.assertTrue(inside)
                    elif status is A:
                        self.assertFalse(inside)
        hard = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", R, 1), op("M2", R, 2)),
            observations=obs({
                "a": {"M1": P, "M2": P},
                "b": {"M1": A, "M2": P},
                "c": {"M1": A, "M2": A},
            }),
        )
        hard_result = solve(hard)
        self.assertTrue(hard_result.feasible)
        for interp in hard_result.interpretations:
            self.assertEqual(interp.entry_step["a"], 0)
            self.assertEqual(interp.entry_step["b"], 1)
            self.assertIsNone(interp.entry_step["c"])


class InfeasibleCasesTest(unittest.TestCase):
    def test_stack_size_exceeds_page_count(self):
        case = Case(
            pages=("a", "b"),
            operations=(op("M1", R, 3),),
            observations=obs({}),
        )
        self.assertFalse(solve(case).feasible)

    def test_non_monotonic_stack_sizes(self):
        case = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", R, 2), op("M2", R, 1)),
            observations=obs({}),
        )
        self.assertFalse(solve(case).feasible)

    def test_observation_contradiction_present_but_never_inside(self):
        case = Case(
            pages=("a", "b"),
            operations=(op("M1", R, 1),),
            observations=obs({
                "a": {"M1": P},
                "b": {"M1": P},
            }),
        )
        self.assertFalse(solve(case).feasible)

    def test_absent_mark_but_forced_inside(self):
        case = Case(
            pages=("a", "b"),
            operations=(op("M1", R, 1), op("M2", R, 2)),
            observations=obs({
                "a": {"M1": P, "M2": P},
                "b": {"M1": A, "M2": A},
            }),
        )
        self.assertFalse(solve(case).feasible)

    def test_precedence_unsatisfiable(self):
        case = Case(
            pages=("a", "b"),
            operations=(op("M1", L, 2),),
            observations=obs({
                "a": {"M1": P},
                "b": {"M1": P},
            }),
            precedence=(("a", "b"), ("b", "a")),
        )
        result = solve(case)
        self.assertFalse(result.feasible)


class LeftEndConstraintTest(unittest.TestCase):
    """仅允许左端：新批只能出现在左侧。"""

    def setUp(self):
        self.case = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", L, 1), op("M2", L, 3)),
            observations=obs({
                "a": {"M1": P, "M2": P},
                "b": {"M1": A, "M2": P},
                "c": {"M1": A, "M2": P},
            }),
        )
        self.result = solve(self.case)

    def test_all_orders_have_new_batch_on_left(self):
        self.assertTrue(self.result.feasible)
        self.assertTrue(self.result.exhaustive)
        self.assertEqual(len(self.result.interpretations), 2)
        for interp in self.result.interpretations:
            self.assertEqual(interp.final_order[-1], "a")
            self.assertEqual(interp.entry_side["b"], L)
            self.assertEqual(interp.entry_side["c"], L)
        orders = {i.final_order for i in self.result.interpretations}
        self.assertEqual(orders, {("b", "c", "a"), ("c", "b", "a")})

    def test_precedence_picks_single_order(self):
        self.case = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", L, 1), op("M2", L, 3)),
            observations=self.case.observations,
            precedence=(("b", "c"),),
        )
        result = solve(self.case)
        self.assertEqual(len(result.interpretations), 1)
        self.assertEqual(
            result.interpretations[0].final_order, ("b", "c", "a"))


class NeverEnteredPagesTest(unittest.TestCase):
    """未叠放页只能在整叠最外端（左前缀/右后缀）。"""

    def setUp(self):
        self.case = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", R, 1), op("M2", R, 2)),
            observations=obs({
                "a": {"M1": P, "M2": P},
                "b": {"M1": A, "M2": P},
                "c": {"M1": A, "M2": A},
            }),
        )
        self.result = solve(self.case)

    def test_outer_end_placements_only(self):
        self.assertTrue(self.result.feasible)
        orders = {i.final_order for i in self.result.interpretations}
        self.assertEqual(orders, {
            ("a", "b", "c"), ("c", "a", "b"),
        })
        for interp in self.result.interpretations:
            self.assertIsNone(interp.entry_step["c"])
            positions = {p: k for k, p in enumerate(interp.final_order)}
            self.assertIn(positions["c"], (0, 2))

    def test_necessary_pair_across_ambiguous_placement(self):
        self.assertEqual(
            self.result.necessary_same_entry_batch, frozenset())
        self.assertEqual(
            self.result.necessary_co_punched, frozenset({("a", "b")}))


class ExplicitPagesModeTest(unittest.TestCase):
    """显式给出每道工序的连续页段。"""

    def test_nested_segments_accepted(self):
        case = Case(
            pages=("a", "b", "c", "d"),
            operations=(
                op("M1", R, pages={"a", "b"}),
                op("M2", R, pages={"a", "b", "c"}),
                op("M3", L, pages={"a", "b", "c", "d"}),
            ),
            observations=obs({
                "a": {"M1": P, "M2": P, "M3": P},
                "b": {"M1": P, "M2": P, "M3": P},
                "c": {"M1": A, "M2": P, "M3": P},
                "d": {"M1": A, "M2": A, "M3": P},
            }),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        self.assertTrue(result.exhaustive)
        interp = result.interpretations[0]
        self.assertEqual(interp.entry_step["d"], 2)
        self.assertEqual(interp.entry_side["d"], L)
        self.assertEqual(interp.entry_step["c"], 1)
        self.assertEqual(interp.entry_side["c"], R)

    def test_contradictory_observation_rejected(self):
        case = Case(
            pages=("a", "b"),
            operations=(op("M1", R, pages={"a", "b"}),),
            observations=obs({"a": {"M1": A}, "b": {"M1": P}}),
        )
        self.assertFalse(solve(case).feasible)

    def test_non_nested_segments_rejected(self):
        case = Case(
            pages=("a", "b", "c"),
            operations=(
                op("M1", R, pages={"a", "b"}),
                op("M2", R, pages={"b", "c"}),
            ),
            observations=obs({
                "a": {"M1": P, "M2": A},
                "b": {"M1": P, "M2": P},
                "c": {"M1": A, "M2": P},
            }),
        )
        self.assertFalse(solve(case).feasible)

    def test_mixed_mode_rejected(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a", "b"),
                operations=(
                    op("M1", R, stack_size=1),
                    op("M2", R, pages={"a", "b"}),
                ),
                observations=obs({}),
            )


class InterleavingEndsTest(unittest.TestCase):
    """左右两端交替扩张的交错场景。"""

    def setUp(self):
        # M1: {a}；M2 左加 b；M3 右加 c；M4 左加 d → 最终 d,b,a,c
        self.case = Case(
            pages=("a", "b", "c", "d"),
            operations=(
                op("M1", E, 1),
                op("M2", L, 2),
                op("M3", R, 3),
                op("M4", L, 4),
            ),
            observations=obs({
                "a": {"M1": P, "M2": P, "M3": P, "M4": P},
                "b": {"M1": A, "M2": P, "M3": P, "M4": P},
                "c": {"M1": A, "M2": A, "M3": P, "M4": P},
                "d": {"M1": A, "M2": A, "M3": A, "M4": P},
            }),
        )
        self.result = solve(self.case)

    def test_deterministic_interleaved_order(self):
        self.assertTrue(self.result.feasible)
        self.assertEqual(len(self.result.interpretations), 1)
        interp = self.result.interpretations[0]
        self.assertEqual(interp.final_order, ("d", "b", "a", "c"))
        self.assertEqual(interp.entry_side["b"], L)
        self.assertEqual(interp.entry_side["c"], R)
        self.assertEqual(interp.entry_side["d"], L)
        replay = interp.replay
        self.assertEqual(
            [st.side_used for st in replay.steps],
            [None, L, R, L],
        )
        self.assertEqual(
            replay.steps[3].cumulative_left, ("d", "b"))
        self.assertEqual(
            replay.steps[3].cumulative_right, ("c",))

    def test_all_pages_co_punched_in_last_step(self):
        # 全部四页在 M4 同段，但入批批次两两不同 → 无同入批必然对
        self.assertEqual(
            self.result.necessary_same_entry_batch, frozenset())
        all_pairs = frozenset({
            ("a", "b"), ("a", "c"), ("a", "d"),
            ("b", "c"), ("b", "d"), ("c", "d"),
        })
        self.assertEqual(self.result.necessary_co_punched, all_pairs)


class EmptyBatchTest(unittest.TestCase):
    """规模持平的工序：无新批插入，side_used 为 None。"""

    def test_flat_size_step(self):
        case = Case(
            pages=("a", "b"),
            operations=(
                op("M1", R, 2),
                op("M2", E, 2),
                op("M3", R, 2),
            ),
            observations=obs({
                "a": {"M1": P, "M2": P, "M3": P},
                "b": {"M1": P, "M2": P, "M3": P},
            }),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        replay = result.interpretations[0].replay
        self.assertIsNone(replay.steps[1].side_used)
        self.assertEqual(replay.steps[1].inserted_batch, tuple())
        self.assertEqual(replay.steps[1].segment, ("a", "b"))
        self.assertEqual(
            result.necessary_same_entry_batch, frozenset({("a", "b")}))


class TwelvePageBoundaryTest(unittest.TestCase):
    """题面上限 12 页：强约束实例可快速穷尽，弱约束实例验证上限语义。"""

    def _build_partial_stack_case(self):
        # 12 页、4 道工序，段规模 1→2→3→4：只有 4 页进入打孔段，
        # 其余 8 页两孔皆 ABSENT，只能做未叠放外端页。
        pages = tuple(f"p{i}" for i in range(12))
        operations = (
            op("M1", E, 1),
            op("M2", E, 2),
            op("M3", E, 3),
            op("M4", E, 4),
        )
        observations = {}
        for page in pages[4:]:
            observations[page] = {
                "M1": A, "M2": A, "M3": A, "M4": A}
        return Case(
            pages=pages,
            operations=operations,
            observations=obs(observations),
        )

    def test_twelve_pages_partial_stack_exhaustive(self):
        case = self._build_partial_stack_case()
        result = solve(case)
        self.assertTrue(result.feasible)
        # 8 个未叠放页的身份不进入入批映射，完整入批分配共 24 个，
        # 在默认入批上限内可穷尽；但每个分配对应多个左/右端页序，
        # 不同最终页序总数超过默认页序预算。
        self.assertTrue(result.entry_exhaustive)
        self.assertFalse(result.order_exhaustive)
        for interp in result.interpretations:
            self.assertEqual(len(interp.final_order), 12)
            self.assertEqual(len(set(interp.final_order)), 12)
            punched = {
                p for p, e in interp.entry_step.items() if e is not None
            }
            self.assertEqual(len(punched), 4)
            # 四个工序段在最终页序中连续且逐层嵌套
            positions = {p: k for k, p in enumerate(interp.final_order)}
            prev_lo, prev_hi = None, None
            for t in range(4):
                idx = sorted(
                    positions[p] for p in punched
                    if interp.entry_step[p] <= t
                )
                self.assertEqual(idx, list(range(idx[0], idx[-1] + 1)))
                if prev_lo is not None:
                    self.assertLessEqual(idx[0], prev_lo)
                    self.assertGreaterEqual(idx[-1], prev_hi)
                prev_lo, prev_hi = idx[0], idx[-1]

    def test_twelve_pages_limit_marks_nonexhaustive(self):
        from binding_review.solver import _entries_from_sizes

        case = self._build_partial_stack_case()

        # 入批级触顶：8 个未叠放页的身份不影响 (entry, never) 映射，
        # 完整入批分配共 24 个；用更小的上限强制非穷尽。
        capped_entries, entry_exhaustive = _entries_from_sizes(case, 10)
        self.assertFalse(entry_exhaustive)
        self.assertEqual(len(capped_entries), 10)
        full_entries, full_exhaustive = _entries_from_sizes(
            case, 100_000)
        self.assertTrue(full_exhaustive)
        self.assertEqual(len(full_entries), 24)

        # 页序级触顶：完整求解，入批侧可穷尽，页序预算先耗尽
        order_capped = solve(case, entry_limit=100_000, order_limit=100)
        self.assertTrue(order_capped.feasible)
        self.assertTrue(order_capped.entry_exhaustive)
        self.assertFalse(order_capped.order_exhaustive)
        self.assertEqual(len(order_capped.interpretations), 100)
        for interp in order_capped.interpretations:
            self.assertEqual(len(set(interp.final_order)), 12)

    def test_six_page_growth_exhaustive_entries(self):
        # 6 页、规模 1..6、孔标全未知：6! 个入批分配可穷尽，
        # 页序总数 6!·2^5 超过页序预算 → 入批穷尽但页序非穷尽。
        pages = tuple(f"p{i}" for i in range(6))
        operations = tuple(
            op(f"M{i}", E, stack_size=i + 1) for i in range(6)
        )
        case = Case(
            pages=pages,
            operations=operations,
            observations=obs({}),
        )
        result = solve(case, entry_limit=10_000, order_limit=2_000)
        self.assertTrue(result.entry_exhaustive)
        self.assertFalse(result.order_exhaustive)

    def test_twelve_pages_deterministic(self):
        pages = tuple(f"p{i}" for i in range(12))
        operations = tuple(
            op(f"M{i}", R, stack_size=i + 1) for i in range(12)
        )
        full = {f"M{i}": P for i in range(12)}
        observations = {}
        for k, page in enumerate(pages):
            observations[page] = dict(full)
            for i in range(k):
                observations[page][f"M{i}"] = A
        case = Case(
            pages=pages,
            operations=operations,
            observations=obs(observations),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        self.assertTrue(result.exhaustive)
        self.assertEqual(len(result.interpretations), 1)
        self.assertEqual(
            result.interpretations[0].final_order, pages)


class SinglePageBoundaryTest(unittest.TestCase):
    def test_single_page_single_operation(self):
        case = Case(
            pages=("only",),
            operations=(op("M1", E, 1),),
            observations=obs({"only": {"M1": P}}),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        self.assertEqual(
            result.interpretations[0].final_order, ("only",))
        self.assertEqual(
            result.interpretations[0].entry_step["only"], 0)

    def test_single_page_never_entered(self):
        case = Case(
            pages=("only",),
            operations=(op("M1", R, 1),),
            observations=obs({"only": {"M1": A}}),
        )
        # 规模 1 要求段内有一页，但该页观测为无孔 → 不可行
        self.assertFalse(solve(case).feasible)


class EntryLimitTest(unittest.TestCase):
    """入批枚举触顶：非穷尽标记如实给出。"""

    def test_entry_limit_marks_nonexhaustive(self):
        pages = tuple(f"p{i}" for i in range(5))
        operations = (
            op("M1", E, 2),
            op("M2", E, 4),
        )
        case = Case(
            pages=pages,
            operations=operations,
            observations=obs({}),
        )
        full = solve(case)
        capped = solve(case, entry_limit=3)
        self.assertTrue(full.entry_exhaustive)
        self.assertFalse(capped.entry_exhaustive)
        self.assertTrue(capped.feasible)
        self.assertLessEqual(len(capped.interpretations), len(full.interpretations))


class CrossBatchPrecedenceTest(unittest.TestCase):
    """已知页序先后跨越不同批次时的端选择剪枝。"""

    def test_precedence_forces_insert_side(self):
        # 初始批 {a}；第二批 {b,c} 两端均可；约束 a 在 b 之前 →
        # 新批只能放在右端，最终页序为 a + (b,c) 的拓扑序。
        case = Case(
            pages=("a", "b", "c"),
            operations=(op("M1", E, 1), op("M2", E, 3)),
            observations=obs({
                "a": {"M1": P, "M2": P},
                "b": {"M1": A, "M2": P},
                "c": {"M1": A, "M2": P},
            }),
            precedence=(("a", "b"),),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        orders = {i.final_order for i in result.interpretations}
        self.assertEqual(orders, {("a", "b", "c"), ("a", "c", "b")})
        for interp in result.interpretations:
            self.assertEqual(interp.entry_side["b"], R)
            self.assertEqual(interp.entry_side["c"], R)

    def test_precedence_against_allowed_side_is_infeasible(self):
        # 仅允许左端插入，但先后约束要求新批页在初始批页之前 → 可行；
        # 反向约束则与左端规则冲突。
        base_obs = {
            "a": {"M1": P, "M2": P},
            "b": {"M1": A, "M2": P},
        }
        ok = Case(
            pages=("a", "b"),
            operations=(op("M1", L, 1), op("M2", L, 2)),
            observations=obs(base_obs),
            precedence=(("b", "a"),),
        )
        self.assertTrue(solve(ok).feasible)
        bad = Case(
            pages=("a", "b"),
            operations=(op("M1", L, 1), op("M2", L, 2)),
            observations=obs(base_obs),
            precedence=(("a", "b"),),
        )
        self.assertFalse(solve(bad).feasible)


class ReplayWorkflowTest(unittest.TestCase):
    """端到端：必然页对、歧义页对与两份带页序的工序重放文本。"""

    def test_full_review_workflow_text(self):
        case = Case(
            pages=("a", "b", "c", "d"),
            operations=(op("M1", E, 2), op("M2", E, 3)),
            observations=obs({
                p: {"M1": U, "M2": U} for p in ("a", "b", "c", "d")
            }),
        )
        result = solve(case)
        self.assertTrue(result.feasible)
        self.assertTrue(result.exhaustive)

        pair = ("a", "b")
        self.assertIn(pair, result.ambiguous_pairs)
        positive, negative = result.pair_replays[pair]
        pos_text = positive.render_text()
        neg_text = negative.render_text()
        # 两份重放都带最终页序与逐工序记录
        for text in (pos_text, neg_text):
            self.assertIn("最终页序", text)
            self.assertIn("M1", text)
            self.assertIn("M2", text)
            self.assertIn("未叠放页", text)
        self.assertNotEqual(pos_text, neg_text)

        # 正向重放两页同段；对照重放其中一页未叠放
        self.assertTrue(
            any(set(pair) <= set(st.segment) for st in positive.steps))
        neg_never = {
            p for p, e in negative.entry_step.items() if e is None
        }
        self.assertTrue(set(pair) & neg_never)

        # 每个重放的累计左链 + 初始批 + 累计右链，恰好是最终页序
        # 去掉未叠放页后的序列（未叠放页位于整叠最外端）。
        for replay in (positive, negative):
            last = replay.steps[-1]
            initial = tuple(
                p for p in replay.final_order
                if replay.entry_step[p] == 0
            )
            never = {
                p for p, e in replay.entry_step.items() if e is None
            }
            stacked = tuple(
                p for p in replay.final_order if p not in never
            )
            self.assertEqual(
                last.cumulative_left + initial + last.cumulative_right,
                stacked,
            )
            # 未叠放页只出现在叠放段区间之外（最左前缀和/或最右后缀）
            if never:
                stacked_positions = [
                    i for i, p in enumerate(replay.final_order)
                    if p not in never
                ]
                lo, hi = min(stacked_positions), max(stacked_positions)
                for i, p in enumerate(replay.final_order):
                    if p in never:
                        self.assertTrue(i < lo or i > hi)


class InputValidationTest(unittest.TestCase):
    def test_duplicate_pages(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a", "a"),
                operations=(op("M1", R, 1),),
                observations=obs({}),
            )

    def test_duplicate_marks(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a", "b"),
                operations=(op("M1", R, 1), op("M1", R, 2)),
                observations=obs({}),
            )

    def test_operation_requires_exactly_one_spec(self):
        with self.assertRaises(ValueError):
            Operation(mark="M1", side=R)
        with self.assertRaises(ValueError):
            Operation(
                mark="M1", side=R, stack_size=1,
                pages=frozenset({"a"}),
            )

    def test_unknown_page_in_observation(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a",),
                operations=(op("M1", R, 1),),
                observations=obs({"ghost": {"M1": P}}),
            )

    def test_unknown_mark_in_observation(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a",),
                operations=(op("M1", R, 1),),
                observations=obs({"a": {"M9": P}}),
            )

    def test_bad_status_string_normalized_at_build(self):
        with self.assertRaises(ValueError):
            Case(
                pages=("a",),
                operations=(op("M1", R, 1),),
                observations=obs({"a": {"M1": "maybe"}}),
            )

    def test_zero_stack_size(self):
        with self.assertRaises(ValueError):
            Operation(mark="M1", side=R, stack_size=0)


if __name__ == "__main__":
    unittest.main()
