"""边界：半开区间端点相切、自定义刻度 tick、视界裁剪、遮挡行无约束。"""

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

from tests._helpers import D, L, X, SolverCase

TD1 = ReadoutMode(Direction.TOP_DOWN, 1)


class HalfOpenBoundaryTest(SolverCase):
    def test_touching_endpoint_is_not_intersection(self):
        """灯在曝光结束的同一时刻亮起（[e+E, ...)），按半开区间不算亮。"""
        # 行0 [0,1) 暗，行1 [1,2) 亮；灯固定 [1,2) 恰好切于行0右端点
        frame = FrameSpec(0, 0, (D, L))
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

    def test_light_ending_at_exposure_start_stays_dark(self):
        """灯在曝光开始时刻熄灭（..., e) 对 [e, e+E)），同样不算相交。"""
        # 行0 [0,1) 暗，行1 [1,2) 暗；灯固定 [-1,0) 切于行0左端点
        frame = FrameSpec(0, 0, (D, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        light = LightSpec(
            start_lo_ticks=-1,
            start_hi_ticks=-1,
            duration_lo_ticks=1,
            duration_hi_ticks=1,
        )
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
            horizon_lo_ticks=-2,
            horizon_hi_ticks=3,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        # 两灯都被固定到同一时刻 [-1,0)，唯一关系是同时；切点不算相交
        self.assert_relations(result, {Relation.SIMULTANEOUS})

    def test_occluded_rows_impose_no_constraint(self):
        """遮挡行即使在轨迹中被灯扫过，也不参与亮/暗判定。"""
        # 行0遮挡、行1亮、行2遮挡：灯区间可以任意延伸到遮挡行
        frame = FrameSpec(0, 0, (X, L, X))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        light = LightSpec(duration_lo_ticks=1, duration_hi_ticks=5)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=light,
            light_b=light,
            horizon_lo_ticks=-3,
            horizon_hi_ticks=9,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assertEqual(len(result.relations), 3)
        # 存在一条时长拉满、覆盖遮挡行的轨迹
        any_long = any(
            tr.light_a_duration >= 5 or tr.light_b_duration >= 5
            for tr in result.witnesses.values()
        )
        self.assertTrue(any_long)

    def test_custom_tick_is_accepted_as_metadata(self):
        """tick=2 表示刻度间距，求解仍在整数刻度索引上进行并通过复核。"""
        frame = FrameSpec(0, 4, (L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=8)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=2,
            light_a=LightSpec(duration_lo_ticks=2, duration_hi_ticks=2),
            light_b=LightSpec(duration_lo_ticks=2, duration_hi_ticks=2),
            tick=2,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assertEqual(problem.tick, 2)


class HorizonTest(SolverCase):
    def test_horizon_contradiction_without_observations(self):
        """灯起点范围与全局视界没有交集时，矛盾核为空并给出视界阶段诊断。"""
        frame = FrameSpec(0, 0, (RowState.DARK,))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        # 灯自身范围合法 [5, 8]，但问题视界只到 3：有效起点候选域为空
        light = LightSpec(
            start_lo_ticks=5,
            start_hi_ticks=8,
            duration_lo_ticks=1,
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
        self.assertFalse(result.feasible)
        self.assertEqual(result.contradiction.stage, "light_domains")
        self.assertEqual(result.contradiction.conflicting_observations, ())

    def test_horizon_is_defaulted_from_exposure_windows(self):
        """不显式给视界时，由全部曝光窗口（含遮挡行）外扩推出。"""
        frame = FrameSpec(0, 0, (X, L))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=2,
            light_a=LightSpec(duration_lo_ticks=1),
            light_b=LightSpec(duration_lo_ticks=1),
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
