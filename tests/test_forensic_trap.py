"""题面关键陷阱：画面里先看见甲，不代表甲真实先亮起。

滚动快门逐行曝光，再叠加遮挡行与片间空档，
"可见亮行在画面中的上下顺序" 与 "灯真实起点 t_a / t_b 的先后" 可能脱钩。
"""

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


class OccludedUpperRowsTrapTest(SolverCase):
    def test_b_can_truly_start_first_while_a_is_first_visible(self):
        """乙先亮并扫过被遮挡的上半帧，甲后亮成为可见区域第一盏灯。

        单帧（top_down, step=1, E=1），4 行：
            row0, row1 遮挡（窗口 [0,1)、[1,2)）；
            row2 亮 [2,3)；row3 暗 [3,4)。
        乙取 [0,2)：只与遮挡行相交，在 row2 开始时刻恰好熄灭（半开不相交），
        画面上完全看不见乙；甲取 [1,3) 照亮 row2，是可见的第一盏灯，
        而乙的真实起点 0 严格早于甲的 1。
        """
        frame = FrameSpec(0, 0, (X, X, L, D))
        seg = SegmentSpec((frame,), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(duration_lo_ticks=2, duration_hi_ticks=2),
            light_b=LightSpec(duration_lo_ticks=1, duration_hi_ticks=2),
            horizon_lo_ticks=0,
            horizon_hi_ticks=9,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)

        # 乙真实在先（a_after_b）必须可行
        self.assertIn(Relation.A_AFTER_B, result.relations)
        # 观察不足以排除甲先亮（甲可在遮挡期亮起），三种关系全部成立
        self.assertEqual(
            set(result.relations),
            {
                Relation.A_BEFORE_B,
                Relation.SIMULTANEOUS,
                Relation.A_AFTER_B,
            },
        )

        # 必须存在"乙真实在先、且其亮光只落在遮挡行"的见证：
        # 画面里找不到乙先亮的证据，但乙的真实起点确实可以更早
        hidden_witnesses = [
            tr
            for tr in result.witnesses.values()
            if tr.light_b_start < tr.light_a_start
            and all(
                r.observed is RowState.OCCLUDED or not r.lit_by_b
                for fr in tr.frames
                for r in fr.rows
            )
        ]
        self.assertTrue(
            hidden_witnesses,
            msg="缺少乙真实在先且亮光仅落在遮挡行的见证",
        )
        hidden = hidden_witnesses[0]
        # 该见证里可见第一亮行 row2 由后亮的甲照亮
        row2 = next(
            r for fr in hidden.frames for r in fr.rows if r.row == 2
        )
        self.assertTrue(row2.lit_by_a)

    def test_gap_between_segments_breaks_visual_ordering(self):
        """片间空档 + 重叠帧起点范围：乙在片段1先亮，但片段0帧可以更晚。"""
        f0 = FrameSpec(0, 4, (L, D))   # 片段0：只可能看到甲
        f1 = FrameSpec(0, 4, (L, D))   # 片段1：只可能看到乙
        seg0 = SegmentSpec((f0,), (TD1,), frame_period_ticks=10)
        seg1 = SegmentSpec((f1,), (TD1,), frame_period_ticks=10)
        problem = Problem(
            segments=(seg0, seg1),
            exposure_ticks=1,
            light_a=LightSpec(0, 4, 1, 1),
            light_b=LightSpec(0, 4, 1, 1),
            mode_switch_allowed_after=frozenset({0}),
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        self.assertEqual(
            set(result.relations),
            {
                Relation.A_BEFORE_B,
                Relation.SIMULTANEOUS,
                Relation.A_AFTER_B,
            },
        )
        after = result.witnesses[Relation.A_AFTER_B]
        # 关系标签与真实起点一致：A_AFTER_B 即甲的真实起点严格更晚
        self.assertGreater(after.light_a_start, after.light_b_start)
        # 每条关系只存档一条见证；穷举全部读出配置确认：
        # 存在"按播放先看到甲的片段0，但该帧起点反而更晚"的可行分配
        from lightseq.solver import _enumerate_readouts, _solve_lights

        reversed_playback = []
        for cfg in _enumerate_readouts(problem):
            if cfg.frame_starts[0][0] > cfg.frame_starts[1][0]:
                reversed_playback.extend(tr for _, tr in _solve_lights(problem, cfg))
        self.assertTrue(
            reversed_playback,
            msg="缺少片段0帧起点晚于片段1的片间交错见证",
        )


class MultiFrameRollingTrapTest(SolverCase):
    def test_lower_row_earlier_frame_does_not_pin_real_order(self):
        """甲首次出现在下一帧的低行，乙在上一帧的高行，真实先后仍可反转。

        top_down 下高行曝光更晚；两帧帧起点各自有范围，
        跨帧的行时间窗可能交错，定序不能只看行号大小。
        """
        # 帧0：row0 暗、row1 亮（乙的候选窗口之一）
        # 帧1：row0 亮（甲）、row1 暗
        f0 = FrameSpec(0, 2, (D, L))
        f1 = FrameSpec(3, 5, (L, D))
        seg = SegmentSpec(
            (f0, f1), (TD1,), frame_period_ticks=4
        )
        problem = Problem(
            segments=(seg,),
            exposure_ticks=1,
            light_a=LightSpec(duration_lo_ticks=1, duration_hi_ticks=1),
            light_b=LightSpec(duration_lo_ticks=1, duration_hi_ticks=1),
            horizon_lo_ticks=-1,
            horizon_hi_ticks=8,
        )
        result = solve(problem)
        self.assert_witnesses_verify(problem, result)
        # 帧起点范围让两个曝光窗口可前可后：
        # 甲先、乙先都成立；同时亮起被整数刻度与暗行布局排除
        self.assertEqual(
            set(result.relations),
            {
                Relation.A_BEFORE_B,
                Relation.A_AFTER_B,
            },
        )
        after = result.witnesses[Relation.A_AFTER_B]
        # 关系标签与真实起点一致：A_AFTER_B 即甲的真实起点严格更晚
        self.assertGreater(after.light_a_start, after.light_b_start)
        self.assertEqual(after.relation, Relation.A_AFTER_B)
        # 乙在更早播放的帧0里被看到；存在甲真实起点严格更早的反向见证
        before = result.witnesses[Relation.A_BEFORE_B]
        self.assertLess(before.light_a_start, before.light_b_start)
