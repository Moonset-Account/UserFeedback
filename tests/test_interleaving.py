"""交错情况：掉帧跨整周期、片间模式切换规则、片间定序歧义。"""

from __future__ import annotations

from lightseq import (
    Direction,
    FrameSpec,
    LightSpec,
    Problem,
    ReadoutMode,
    Relation,
    SegmentSpec,
    solve,
)

from tests._helpers import D, L, X, SolverCase

TD1 = ReadoutMode(Direction.TOP_DOWN, 1)
TD2 = ReadoutMode(Direction.TOP_DOWN, 2)
BU1 = ReadoutMode(Direction.BOTTOM_UP, 1)


class DroppedFrameTest(SolverCase):
    def test_dropped_frames_span_whole_periods(self):
        """第二帧前掉 1 帧：起点差必须恰好是 2 个帧周期，越界即无配置。"""
        f0 = FrameSpec(0, 0, (L, D))
        f1 = FrameSpec(19, 21, (L, D), dropped_before=1)
        seg = SegmentSpec((f0, f1), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(duration_lo_ticks=1, duration_hi_ticks=2),
            light_b=LightSpec(duration_lo_ticks=1, duration_hi_ticks=2),
        )
        # s1 = s0 + 20 = 20，落在 [19,21] 内
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        starts = result.witnesses[Relation.A_BEFORE_B].frame_starts[0]
        self.assertEqual(starts, (0, 20))

    def test_dropped_frame_range_contradiction_is_readout_stage(self):
        """掉帧跨距把第二帧推出起点范围：读出阶段即矛盾。"""
        f0 = FrameSpec(0, 0, (L,))
        f1 = FrameSpec(0, 5, (L,), dropped_before=1)
        seg = SegmentSpec((f0, f1), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(duration_lo_ticks=1),
            light_b=LightSpec(duration_lo_ticks=1),
        )
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertEqual(result.contradiction.stage, "readout")
        self.assertEqual(result.n_readout_configs, 0)


class ModeSwitchTest(SolverCase):
    def _two_segment_problem(self, allowed_after):
        # 片段0：top_down 下 row0 最早亮；片段1：要求 row1 比 row0 更早被照亮，
        # 只有 bottom_up 能解释，因此两个片段必须使用不同模式。
        f0 = FrameSpec(0, 0, (L, D))
        f1 = FrameSpec(10, 10, (D, L))
        seg0 = SegmentSpec((f0,), (TD1, BU1), frame_period_ticks=10)
        seg1 = SegmentSpec((f1,), (TD1, BU1), frame_period_ticks=10)
        return Problem(
            segments=(seg0, seg1),
            exposure_ticks=1,
            light_a=LightSpec(
                start_lo_ticks=0, start_hi_ticks=0,
                duration_lo_ticks=1, duration_hi_ticks=1,
            ),
            light_b=LightSpec(
                start_lo_ticks=10, start_hi_ticks=10,
                duration_lo_ticks=1, duration_hi_ticks=1,
            ),
            mode_switch_allowed_after=frozenset(allowed_after),
            horizon_lo_ticks=-1,
            horizon_hi_ticks=13,
        )

    def test_switch_allowed_at_marked_gap(self):
        problem = self._two_segment_problem({0})
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        witness = next(iter(result.witnesses.values()))
        self.assertEqual(
            witness.modes[0].direction, Direction.TOP_DOWN
        )
        self.assertEqual(
            witness.modes[1].direction, Direction.BOTTOM_UP
        )

    def test_switch_at_unmarked_gap_is_rejected(self):
        problem = self._two_segment_problem(frozenset())
        result = solve(problem)
        self.assertFalse(result.feasible)
        # 存在读出配置（两片段同模式），但观察无法满足 → 观察阶段矛盾
        self.assertGreater(result.n_readout_configs, 0)
        self.assertEqual(result.contradiction.stage, "observations")

    def test_at_most_one_switch_across_three_segments(self):
        """三个片段需要两次方向反转，但全程最多切换一次 → 不可行。"""
        f0 = FrameSpec(0, 0, (L, D))
        f1 = FrameSpec(10, 10, (D, L))
        f2 = FrameSpec(20, 20, (L, D))
        seg0 = SegmentSpec((f0,), (TD1, BU1), frame_period_ticks=10)
        seg1 = SegmentSpec((f1,), (TD1, BU1), frame_period_ticks=10)
        seg2 = SegmentSpec((f2,), (TD1, BU1), frame_period_ticks=10)
        light_a = LightSpec(0, 0, 1, 1)
        # 乙需要在 t=10（seg1 亮行）与 t=20（seg2 亮行）附近出现：
        # 单灯只亮一次无法覆盖，放宽起点后由配置层面的切换次数决定不可行
        light_b = LightSpec(10, 20, 1, 1)
        problem = Problem(
            segments=(seg0, seg1, seg2),
            exposure_ticks=1,
            light_a=light_a,
            light_b=light_b,
            mode_switch_allowed_after=frozenset({0, 1}),
            horizon_lo_ticks=-1,
            horizon_hi_ticks=23,
        )
        # light_b 固定 20 与 seg2 row0 同时刻，seg2 必须 top_down；
        # seg1 必须 bottom_up、seg0 必须 top_down → 需要两次切换
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assertIsNotNone(result.contradiction)

    def test_step_candidate_filtering(self):
        """步长候选中只有 step=2 能让暗行避开乙的灯区间。"""
        # 甲 [0,1) 固定照亮 row0；乙 [1,3) 照亮 row1。
        # step=1: row2 窗口 [2,3) 与乙严格相交 → 与暗行矛盾，无候选
        # step=2: row2 窗口 [4,5)，乙 [1,3) 不相交 → 可行
        frame = FrameSpec(0, 0, (L, L, D))
        seg = SegmentSpec((frame,), (TD1, TD2), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(0, 0, 1, 1),
            light_b=LightSpec(1, 1, 2, 2),
            horizon_lo_ticks=0,
            horizon_hi_ticks=8,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        witness = next(iter(result.witnesses.values()))
        self.assertEqual(witness.modes[0].step_ticks, 2)


class CrossSegmentAmbiguityTest(SolverCase):
    def test_gap_ambiguity_allows_all_three_relations(self):
        """两个片段的帧起点范围重叠时，片间空档让两灯真实定序完全自由。"""
        f0 = FrameSpec(0, 4, (L, D))
        f1 = FrameSpec(0, 4, (D, L))
        seg0 = SegmentSpec((f0,), (TD1,), frame_period_ticks=10)
        seg1 = SegmentSpec((f1,), (TD1,), frame_period_ticks=10)
        # 甲只在片段0可见、乙只在片段1可见，各自固定到行0/行1窗口
        light_a = LightSpec(0, 4, 1, 1)
        light_b = LightSpec(1, 5, 1, 1)
        problem = Problem(
            segments=(seg0, seg1),
            exposure_ticks=1,
            light_a=light_a,
            light_b=light_b,
            mode_switch_allowed_after=frozenset({0}),
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assert_relations(
            result,
            {
                Relation.A_BEFORE_B,
                Relation.SIMULTANEOUS,
                Relation.A_AFTER_B,
            },
        )
        after = result.witnesses[Relation.A_AFTER_B]
        self.assertGreater(after.light_a_start, after.light_b_start)
        # 存在见证：乙所在片段1的帧起点反而更早，画面顺序与真实定序脱钩
        reversed_playback = [
            tr
            for tr in result.witnesses.values()
            if tr.frame_starts[1][0] < tr.frame_starts[0][0]
        ]
        self.assertTrue(reversed_playback)
