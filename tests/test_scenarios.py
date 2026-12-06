"""题面要求的业务场景与边界/交错情况测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from oracle import brute_force  # noqa: E402

from projector_verify import (  # noqa: E402
    BeatBounds,
    Case,
    PeriodRange,
    Row,
    Segment,
    analyze_period,
    best_phases,
    inspect_candidate,
    narrative_alias_case,
    narrative_mismatch_case,
    narrative_same_device_case,
    observation_signature,
    verify_case,
)
from projector_verify.synthetic import generate_case  # noqa: E402


def _wrap_alias_case(*, add_contradictory_occluded: bool = False) -> Case:
    """手算可核对的跨零别名案件：t=[8,9,10,11,12] -> 亮亮亮暗暗。"""
    times = [8, 9, 10, 11, 12]
    labels = [True, True, True, False, False]
    segments = [
        Segment.from_arrays("clip_a", times, labels),
        Segment.from_arrays("clip_b", times, labels),
    ]
    calibration = Segment.from_arrays(
        "calibration", times, labels, role="calibration"
    )
    if add_contradictory_occluded:
        # 遮挡行携带与既有观测矛盾的标签，必须被完全忽略
        segments[0].rows.append(Row(time_us=10, bright=False, occluded=True))
        segments[0].rows.append(Row(time_us=8, bright=False, occluded=True))
    return Case(
        name="hand_alias",
        period_range=PeriodRange(8, 24),
        segments=segments,
        calibration=calibration,
    )


class SameDeviceRecoveryTests(unittest.TestCase):
    def test_dense_case_recovers_unique_true_pair_and_phases(self):
        """稠密余数覆盖下，真实 (P=100,K=37) 与三段独立跨零相位唯一恢复。"""
        case, clips = generate_case(
            period_range=(90, 110),
            period=100,
            beats=37,
            n_rows=700,
            span_periods=14.0,
            occlusion_rate=0.0,
            seed=7,
            wrap_phases=True,
        )
        report = verify_case(case)
        self.assertEqual(report.verdict.status, "explained_unique")
        self.assertTrue(report.verdict.same_device_possible)
        self.assertEqual((report.verdict.unique_period,
                          report.verdict.unique_beats), (100, 37))
        self.assertEqual(len(report.candidates), 1)

        view = inspect_candidate(report, "P100-K37")
        phase_by_name = {sv.name: sv.feasible_phases for sv in view.segments}
        self.assertEqual(set(phase_by_name), {"segment_a", "segment_b",
                                              "calibration"})
        for clip in clips:
            self.assertIn(clip.true_phase, phase_by_name[clip.segment.name])
            # 稠密数据把相位钉死到唯一值
            self.assertEqual(phase_by_name[clip.segment.name],
                             [clip.true_phase])

        # 逐行预测：所有未遮挡行必须与观测一致
        for seg_view in view.segments:
            judged = [p for p in seg_view.rows if not p.occluded]
            self.assertTrue(judged)
            self.assertTrue(all(p.match is True for p in judged))
            self.assertEqual(len(seg_view.rows), 700)

    def test_narrative_same_device_case_true_candidate_and_inspection(self):
        """演示用真实 µs 尺度合成案件：真实候选在全量集合中且相位可查。"""
        case, clips = narrative_same_device_case()
        report = verify_case(case)
        self.assertTrue(report.verdict.same_device_possible)
        for clip in clips:
            cid = f"P{clip.true_period}-K{clip.true_beats}"
            cand = report.candidate_by_id(cid)  # 不存在会抛 KeyError
            view = inspect_candidate(report, cid)
            seg_view = next(s for s in view.segments if s.name == clip.segment.name)
            self.assertIn(clip.true_phase, seg_view.feasible_phases)
            self.assertTrue(
                all(p.match is True for p in seg_view.rows if not p.occluded)
            )

    def test_wrap_bright_block_crosses_period_zero(self):
        """亮区跨过周期零点：P=10,K=3,s=8 的窗口 {8,9,0} 必须精确命中。"""
        case = Case(
            name="wrap_only",
            period_range=PeriodRange(10, 10),
            segments=[Segment.from_arrays(
                "w", [8, 9, 10, 11, 12], [True, True, True, False, False])],
        )
        report = verify_case(case)
        keys = {(c.period, c.beats) for c in report.candidates}
        self.assertIn((10, 3), keys)
        view = inspect_candidate(report, "P10-K3")
        seg_view = view.segments[0]
        self.assertEqual(seg_view.feasible_phases, [8])
        # 关键跨零点：t=10 -> r=0 必须预测为亮；t=11 -> r=1 必须为暗
        by_time = {p.time_us: p for p in seg_view.rows}
        self.assertTrue(by_time[10].predicted and by_time[10].match)
        self.assertFalse(by_time[11].predicted and by_time[11].match)
        self.assertTrue(by_time[8].predicted and by_time[9].predicted)


class AliasGroupTests(unittest.TestCase):
    def test_distinct_periods_equivalent_on_observations_are_grouped(self):
        """P=10 与 P=20 在同一组现有观测上等价，必须同组报告而非单选。"""
        case = narrative_alias_case()
        report = verify_case(case)

        c10 = report.candidate_by_id("P10-K3")
        c20 = report.candidate_by_id("P20-K3")
        self.assertEqual(c10.residual, 0)
        self.assertEqual(c20.residual, 0)

        # 只有一个等价组，且同时包含两个设计的别名候选
        self.assertEqual(len(report.equivalence_groups), 1)
        group = report.equivalence_groups[0]
        self.assertIn("P10-K3", group.candidate_ids)
        self.assertIn("P20-K3", group.candidate_ids)
        self.assertIn(10, group.periods)
        self.assertIn(20, group.periods)
        self.assertGreater(len(group.periods), 2)

        # 两个候选在全部现有观测上的预测指纹相同，且等于观测指纹
        fp_bundle = observation_signature  # 仅引用以确认 API 存在
        sig10 = observation_signature(case, c10)
        sig20 = observation_signature(case, c20)
        self.assertEqual(sig10, sig20)
        self.assertEqual(
            sig10,
            tuple(
                (seg.name, i, int(row.bright))
                for seg in case.datasets()
                for i, row in enumerate(seg.rows)
                if not row.occluded
            ),
        )

        # 判定必须是“歧义/可能一致”，且不得给出唯一周期
        self.assertEqual(report.verdict.status, "explained_ambiguous")
        self.assertTrue(report.verdict.same_device_possible)
        self.assertIsNone(report.verdict.unique_period)
        self.assertIn(10, report.verdict.alias_periods)
        self.assertIn(20, report.verdict.alias_periods)

        # 两个别名候选的规范可行相位都是手算的 s=8
        v10 = inspect_candidate(report, "P10-K3")
        v20 = inspect_candidate(report, "P20-K3")
        self.assertEqual(
            [s.feasible_phases for s in v10.segments], [[8], [8], [8]]
        )
        self.assertEqual(
            [s.feasible_phases for s in v20.segments], [[8], [8], [8]]
        )

    def test_naive_minimum_residual_cannot_single_out_period(self):
        """所有报告候选残差均为 0；逐候选 best_phases 验证最小残差并列。"""
        case = _wrap_alias_case()
        report = verify_case(case)
        self.assertTrue(report.candidates)
        for cand in report.candidates:
            self.assertEqual(cand.residual, 0)
            for seg in case.datasets():
                best_score, winners = best_phases(seg, cand.period, cand.beats)
                self.assertEqual(best_score, 0)
                self.assertTrue(winners)
        # P10-K3 的最小残差相位唯一为 8
        score, winners = best_phases(case.segments[0], 10, 3)
        self.assertEqual((score, winners), (0, [8]))

    def test_alias_case_matches_brute_force(self):
        case = narrative_alias_case()
        expected = brute_force(case)
        report = verify_case(case)
        self.assertEqual(
            {(c.period, c.beats) for c in report.candidates},
            set(expected.keys()),
        )


class OcclusionTests(unittest.TestCase):
    def test_occluded_rows_are_excluded_even_with_contradictory_labels(self):
        clean = _wrap_alias_case()
        dirty = _wrap_alias_case(add_contradictory_occluded=True)

        clean_report = verify_case(clean)
        dirty_report = verify_case(dirty)
        self.assertEqual(
            {(c.period, c.beats) for c in dirty_report.candidates},
            {(c.period, c.beats) for c in clean_report.candidates},
        )

        # 遮挡的矛盾行不会造成余数冲突
        analysis = analyze_period(dirty.segments[0], 10)
        self.assertEqual(analysis.conflict_residues, ())

        # 复核视图中遮挡行仍有预测展示，但 match=None 且不计入残差
        view = inspect_candidate(dirty_report, "P10-K3")
        clip_a_view = view.segments[0]
        occ_preds = [p for p in clip_a_view.rows if p.occluded]
        self.assertEqual(len(occ_preds), 2)
        self.assertTrue(all(p.match is None for p in occ_preds))
        judged_mismatch = sum(
            1 for p in clip_a_view.rows if p.match is False
        )
        self.assertEqual(judged_mismatch, 0)
        self.assertEqual(
            sum(1 for p in clip_a_view.rows if not p.occluded), 5
        )

    def test_non_occluded_conflicting_residue_rejects_period(self):
        seg = Segment(
            "conflict",
            [Row(time_us=0, bright=True), Row(time_us=10, bright=False)],
        )
        analysis = analyze_period(seg, 10)
        self.assertEqual(analysis.conflict_residues, (0,))
        self.assertEqual(analysis.feasible_ks, ())
        case = Case(
            name="conflict_range",
            period_range=PeriodRange(10, 10),
            segments=[seg],
        )
        report = verify_case(case)
        self.assertEqual(report.candidates, [])
        self.assertEqual(report.verdict.status, "no_explanation")

    def test_all_rows_occluded_raises(self):
        seg = Segment(
            "all_occ",
            [Row(0, True, occluded=True), Row(1, False, occluded=True)],
        )
        case = Case(
            name="all_occluded",
            period_range=PeriodRange(1, 5),
            segments=[seg],
        )
        with self.assertRaises(ValueError):
            verify_case(case)


class NegativeAndBoundaryTests(unittest.TestCase):
    def test_mismatched_devices_have_no_common_candidate(self):
        case = narrative_mismatch_case()
        expected = brute_force(case)
        self.assertEqual(expected, {})  # 独立预言机同样找不到公共解
        report = verify_case(case)
        self.assertEqual(report.candidates, [])
        self.assertEqual(report.verdict.status, "no_explanation")
        self.assertFalse(report.verdict.same_device_possible)
        self.assertIn("不存在", report.verdict.message)

    def test_period_range_endpoints_inclusive(self):
        case = Case(
            name="endpoint",
            period_range=PeriodRange(10, 10),
            segments=[Segment.from_arrays(
                "s", [8, 9, 10, 11, 12],
                [True, True, True, False, False])],
        )
        report = verify_case(case)
        self.assertTrue(report.candidates)
        self.assertTrue(all(c.period == 10 for c in report.candidates))
        self.assertEqual(report.periods_scanned, 1)

    def test_period_range_validation(self):
        with self.assertRaises(ValueError):
            PeriodRange(0, 10)
        with self.assertRaises(ValueError):
            PeriodRange(20, 10)
        with self.assertRaises(ValueError):
            BeatBounds(0, 5)

    def test_beat_bounds_restrict_enumeration(self):
        case = _wrap_alias_case()
        narrow = Case(
            name="beat_narrow",
            period_range=PeriodRange(8, 24),
            segments=case.segments,
            calibration=case.calibration,
            beat_bounds=BeatBounds(3, 3),
        )
        report = verify_case(narrow)
        self.assertTrue(report.candidates)
        self.assertTrue(all(c.beats == 3 for c in report.candidates))
        # P10-K3 与 P20-K3 仍在
        ids = {c.candidate_id for c in report.candidates}
        self.assertIn("P10-K3", ids)
        self.assertIn("P20-K3", ids)

    def test_inspect_rejects_unknown_candidate_and_bad_phase(self):
        report = verify_case(narrative_alias_case())
        with self.assertRaises(KeyError):
            inspect_candidate(report, "P9999-K1")
        with self.assertRaises(ValueError):
            inspect_candidate(
                report, "P10-K3", selected_phases={"clip_a": 7}
            )
        # 指定合法的非默认相位也能给出全部一致的预测
        # P10-K4 在 clip_a 上的可行相位包含 7（窗口 {7,8,9,0}）
        view = inspect_candidate(
            report, "P10-K4", selected_phases={"clip_a": 7}
        )
        clip_a = next(s for s in view.segments if s.name == "clip_a")
        self.assertEqual(clip_a.selected_phase, 7)
        self.assertTrue(all(p.match for p in clip_a.rows if not p.occluded))

    def test_negative_times_use_cyclic_residues(self):
        """负时刻按整数环取模，跨零模型同样成立。"""
        seg = Segment.from_arrays(
            "neg", [-12, -11, -10, -9, -8],
            [False, False, True, True, True],
        )
        case = Case(
            name="negative_time",
            period_range=PeriodRange(10, 10),
            segments=[seg],
        )
        report = verify_case(case)
        ids = {c.candidate_id for c in report.candidates}
        self.assertIn("P10-K3", ids)
        view = inspect_candidate(report, "P10-K3")
        # t=-10,-9,-8 -> r=0,1,2 为亮块 {0,1,2}，起点 s=0
        self.assertEqual(view.segments[0].feasible_phases, [0])
        by_time = {p.time_us: p for p in view.segments[0].rows}
        self.assertTrue(by_time[-10].predicted)   # r=0 亮
        self.assertTrue(by_time[-9].predicted)    # r=1 亮
        self.assertTrue(by_time[-8].predicted)    # r=2 亮
        self.assertFalse(by_time[-12].predicted)  # r=8 暗
        self.assertFalse(by_time[-11].predicted)   # r=9 暗


if __name__ == "__main__":
    unittest.main(verbosity=2)
