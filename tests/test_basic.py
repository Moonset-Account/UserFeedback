"""正常场景：严格先于、三关系并存、自下而上读出、同时亮起。"""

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
)

from tests._helpers import D, L, X, SolverCase  # noqa: F401  (X 供后续扩展)

TD1 = ReadoutMode(Direction.TOP_DOWN, 1)
BU1 = ReadoutMode(Direction.BOTTOM_UP, 1)


class BasicRelationsTest(SolverCase):
    def test_strict_a_before_b_with_dark_rows(self):
        """暗行把两灯夹在不重叠的曝光窗口内：只能甲先于乙。"""
        # step=3、E=2：行窗口 [0,2) [3,5) [6,8) [9,11)，两两不相交
        td3 = ReadoutMode(Direction.TOP_DOWN, 3)
        frame = FrameSpec(0, 0, (L, L, D, D))
        seg = SegmentSpec((frame,), (td3,), frame_period_ticks=20)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=2,
            # 甲只在第一亮行窗口内，乙只在第二亮行窗口内，暗行把两者隔开
            light_a=LightSpec(
                start_lo_ticks=0, start_hi_ticks=1,
                duration_lo_ticks=1, duration_hi_ticks=2,
            ),
            light_b=LightSpec(
                start_lo_ticks=3, start_hi_ticks=4,
                duration_lo_ticks=1, duration_hi_ticks=2,
            ),
            horizon_lo_ticks=0,
            horizon_hi_ticks=11,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assert_relations(result, {Relation.A_BEFORE_B})
        witness = result.witnesses[Relation.A_BEFORE_B]
        self.assertLess(witness.light_a_start, witness.light_b_start)

    def test_all_three_relations_possible(self):
        """观察不足以定序时，三种关系都应各给出一条见证轨迹。"""
        frame = FrameSpec(0, 0, (L, L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        light = LightSpec(duration_lo_ticks=2, duration_hi_ticks=2)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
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
        simultaneous = result.witnesses[Relation.SIMULTANEOUS]
        self.assertEqual(
            simultaneous.light_a_start, simultaneous.light_b_start
        )

    def test_bottom_up_readout_reverses_row_time_order(self):
        """自下而上读出时，行号越大曝光越早，定序结论随之反转校验。"""
        frame = FrameSpec(0, 0, (L, L, D))
        seg = SegmentSpec((frame,), (BU1,), frame_period_ticks=10)
        # 两灯都必须照亮行0（最晚曝光窗口 [2,3)），乙还须避开暗行 row2
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(
                start_lo_ticks=1, start_hi_ticks=2,
                duration_lo_ticks=1, duration_hi_ticks=2,
            ),
            light_b=LightSpec(
                start_lo_ticks=2, start_hi_ticks=2,
                duration_lo_ticks=1, duration_hi_ticks=1,
            ),
            horizon_lo_ticks=0,
            horizon_hi_ticks=5,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assert_relations(result, {Relation.A_BEFORE_B})
        witness = result.witnesses[Relation.A_BEFORE_B]
        # 乙必须落在行0窗口内且避开行2，起点 >= 2
        self.assertGreaterEqual(witness.light_b_start, 2)
        self.assertLess(witness.light_a_start, witness.light_b_start)

    def test_simultaneous_only_under_tight_bounds(self):
        """收紧灯起点范围后，唯一可行关系是同时。"""
        frame = FrameSpec(0, 0, (D, L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        light = LightSpec(
            start_lo_ticks=1,
            start_hi_ticks=1,
            duration_lo_ticks=1,
            duration_hi_ticks=1,
        )
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
            horizon_lo_ticks=0,
            horizon_hi_ticks=3,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assert_relations(result, {Relation.SIMULTANEOUS})
