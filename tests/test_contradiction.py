"""不可行诊断、输入校验与见证轨迹可重绘性。"""

from __future__ import annotations

from lightseq import (
    Direction,
    FrameSpec,
    LightSpec,
    Problem,
    ReadoutMode,
    Relation,
    RowState,
    SegmentSpec,
    solve,
    verify_trajectory,
)

from tests._helpers import D, L, X, SolverCase

TD1 = ReadoutMode(Direction.TOP_DOWN, 1)


class ContradictionTest(SolverCase):
    def test_lit_dark_lit_pattern_is_infeasible_under_tight_durations(self):
        """亮行要求灯时长 >=2，而任意时长 2 的灯都会撞上中间暗行 → 矛盾。"""
        frame = FrameSpec(0, 0, (L, D, L))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        # 行窗口依次 [0,1) [1,2) [2,3)：照亮行0与行2的灯时长至少 3，
        # 时长 3 必覆盖中间行 [1,2) 暗行；两灯各自也无法只点两端而不碰中间
        light = LightSpec(duration_lo_ticks=3, duration_hi_ticks=3)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
            horizon_lo_ticks=0,
            horizon_hi_ticks=3,
        )
        result = solve(problem)
        self.assert_infeasible_core_minimal(problem, result)
        # 最小矛盾核：中间暗行单独就排除了所有灯候选（时长 3 必穿过它）
        core_states = {
            st for *_, st in result.contradiction.conflicting_observations
        }
        self.assertEqual(core_states, {RowState.DARK})
        self.assertIn("半开区间", result.contradiction.describe())

    def test_removing_any_core_observation_restores_feasibility(self):
        """直接断言：矛盾核里每个观察都是不可缺少的。"""
        frame = FrameSpec(0, 0, (L, D, L, L))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        # 行0与行2/3 都要亮、行1 暗：任何照亮行0和行2的灯必穿过行1
        light = LightSpec(duration_lo_ticks=3, duration_hi_ticks=3)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
            horizon_lo_ticks=0,
            horizon_hi_ticks=4,
        )
        result = solve(problem)
        self.assertFalse(result.feasible)
        self.assert_infeasible_core_minimal(problem, result)


class ValidationTest(SolverCase):
    def test_bad_frame_range_raises(self):
        with self.assertRaises(ValueError):
            FrameSpec(5, 1, (L,))

    def test_bad_exposure_raises(self):
        frame = FrameSpec(0, 0, (L,))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        with self.assertRaises(ValueError):
            Problem(
                segments=(seg,),
                exposure_ticks=0,
                light_a=LightSpec(),
                light_b=LightSpec(),
            )

    def test_bad_light_duration_raises(self):
        with self.assertRaises(ValueError):
            LightSpec(duration_lo_ticks=0)

    def test_bad_switch_gap_index_raises(self):
        frame = FrameSpec(0, 0, (L,))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        with self.assertRaises(ValueError):
            Problem(
                segments=(seg,),
                exposure_ticks=1,
                light_a=LightSpec(),
                light_b=LightSpec(),
                mode_switch_allowed_after=frozenset({2}),
            )

    def test_inconsistent_row_counts_raise(self):
        f0 = FrameSpec(0, 0, (L, D))
        f1 = FrameSpec(0, 0, (L, D, L))
        with self.assertRaises(ValueError):
            SegmentSpec((f0, f1), (TD1,), frame_period_ticks=10)


class TrajectoryRenderTest(SolverCase):
    def test_render_contains_all_rows_and_lights(self):
        frame = FrameSpec(0, 0, (X, L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        # 灯 [1,2) 照亮 row1 [1,3)（半开相交），切于暗行 row2 左端点 3 之外
        problem = Problem(
            segments=(seg,),
            exposure_ticks=2,
            light_a=LightSpec(1, 1, 1, 1),
            light_b=LightSpec(1, 1, 1, 1),
            horizon_lo_ticks=-1,
            horizon_hi_ticks=8,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        text = result.witnesses[Relation.SIMULTANEOUS].render_text()
        self.assertIn("灯甲", text)
        self.assertIn("灯乙", text)
        self.assertIn("r0", text)
        self.assertIn("r1", text)
        self.assertIn("r2", text)
        self.assertIn("X", text)  # 遮挡标记

    def test_verify_reports_tampered_trajectory(self):
        """独立复核必须能抓到被篡改的轨迹（人为制造暗行相交）。"""
        frame = FrameSpec(0, 0, (L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(0, 0, 1, 1),
            light_b=LightSpec(0, 0, 1, 1),
            horizon_lo_ticks=-1,
            horizon_hi_ticks=4,
        )
        result = solve(problem)
        good = result.witnesses[Relation.SIMULTANEOUS]
        # 把甲的时长改到覆盖暗行 row1（窗口 [1,2)）
        from dataclasses import replace

        tampered = replace(good, light_a_duration=3)
        errors = verify_trajectory(problem, tampered)
        self.assertTrue(any("暗" in e for e in errors))
