"""题面要求的边界条件测试：观测窗端点、误差边界、窗外不可见、计数合计。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution import (  # noqa: E402
    DeviceSpec,
    Mark,
    PageObservation,
    Stack,
    evaluate_hypothesis,
    verify_common_job,
)
from attribution.geometry import predict_positions  # noqa: E402

DEV = DeviceSpec("BOUND", 200.0, (50.0,), (300.0,), feed_direction=(1,))
THETA = 10.0
S, D = 1, 300.0


class TestWindowBoundaries(unittest.TestCase):
    def test_prediction_exactly_at_both_window_endpoints_is_visible(self):
        # θ=10, φ=50, k=0 -> y=40+200n；区间恰为 [40,240]。
        page = PageObservation("endpoints", (40.0, 240.0),
                               (Mark(40.0, 0.0), Mark(240.0, 0.0)))
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        self.assertEqual(rep.pages[0].predicted_count, 2)
        self.assertEqual(rep.matched_count, 2)
        self.assertEqual((rep.missing_count, rep.extra_count), (0, 0))

    def test_marks_just_outside_window_are_not_missing(self):
        # 真实链路上 y=40 与 y=240 各一次；窗口只开 [40, 239.999]，
        # 则 240 的那次在窗外，不得计为漏记。
        page = PageObservation("partial", (40.0, 239.999), (Mark(40.0, 0.0),))
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        pr = rep.pages[0]
        positions = [p["position"] for p in pr.predicted]
        self.assertAlmostEqual(positions[0], 40.0, places=6)
        self.assertTrue(all(abs(p - 240.0) > 1.0 for p in positions))
        self.assertEqual(pr.missing_count, 0)
        self.assertEqual(pr.extra_count, 0)
        self.assertEqual(pr.matched_count, 1)

    def test_window_shorter_than_one_period_contains_at_most_one_rep(self):
        page = PageObservation("short", (0.0, 100.0), (Mark(40.0, 0.0),))
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        self.assertEqual(rep.pages[0].predicted_count, 1)
        self.assertEqual(rep.missing_count, 0)

    def test_page_with_no_observations_counts_all_in_window_as_missing(self):
        page = PageObservation("blank", (0.0, 297.0), ())
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        # 窗内预测为 y=40 与 y=240 两次。
        self.assertEqual(rep.pages[0].predicted_count, 2)
        self.assertEqual(rep.missing_count, 2)
        self.assertEqual(rep.extra_count, 0)


class TestErrorBoundaries(unittest.TestCase):
    def test_observed_offset_exactly_error_radius_matches(self):
        preds = predict_positions(
            circumference=200.0, mark_phases=(50.0,), direction=S, spacing=D,
            phase=THETA, page_index=0, interval=(0.0, 100.0),
        )
        exact = preds[0].position  # 40.0
        for delta in (0.0, 0.25, 0.5):
            with self.subTest(delta=delta):
                page = PageObservation(
                    f"e{delta}", (0.0, 100.0),
                    (Mark(exact + delta, error=delta),),
                )
                rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
                self.assertEqual(rep.matched_count, 1)
                self.assertAlmostEqual(rep.max_residual, delta, places=9)

    def test_offset_beyond_error_radius_does_not_match(self):
        page = PageObservation("too-far", (0.0, 100.0), (Mark(40.51, error=0.5),))
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        self.assertEqual(rep.matched_count, 0)
        self.assertEqual(rep.missing_count, 1)
        self.assertEqual(rep.extra_count, 1)

    def test_per_mark_errors_are_independent(self):
        # 两条预测 y=40 / y=240（用宽窗）；第一条误差半径 0.1 但偏移 0.1，
        # 第二条误差半径 1.0 且偏移 0.9 —— 都应按各自半径匹配。
        page = PageObservation(
            "mixed-err", (0.0, 297.0),
            (Mark(40.1, error=0.1), Mark(240.9, error=1.0)),
        )
        rep = evaluate_hypothesis([(None, page, 0)], DEV, S, D, THETA)
        self.assertEqual(rep.matched_count, 2)
        residuals = sorted(m.residual for m in rep.pages[0].matches)
        self.assertAlmostEqual(residuals[0], 0.1, places=9)
        self.assertAlmostEqual(residuals[1], 0.9, places=9)


class TestCrossPageShiftBoundary(unittest.TestCase):
    def test_consecutive_pages_shift_by_exact_spacing(self):
        """同一假设下相邻页对应痕迹的页内位移必须恰为 -d（再叠加 C 圈次）。"""
        rep0 = evaluate_hypothesis(
            [(None, PageObservation("k0", (0.0, 297.0), (Mark(40.0), Mark(240.0))), 0)],
            DEV, S, D, THETA,
        )
        rep1 = evaluate_hypothesis(
            [(None, PageObservation("k1", (0.0, 297.0),
                                    (Mark(140.0),)), 1)],
            DEV, S, D, THETA,
        )
        # k=1: y = 40 + 200n - 300 -> n=2 gives 140（与观测一致）。
        self.assertEqual(rep1.matched_count, 1)
        self.assertAlmostEqual(rep1.pages[0].matches[0].predicted_position, 140.0)
        # 跨页对应的同一圈次分支位移：40 -> 140 看似 +100，实为 -300+2C；
        # 用全局坐标 X=k*d+y 核对连续性。
        m0 = rep0.pages[0].matches[0]
        m1 = rep1.pages[0].matches[0]
        x0 = 0 * D + m0.predicted_position
        x1 = 1 * D + m1.predicted_position
        self.assertAlmostEqual(x0, 40.0)
        self.assertAlmostEqual(x1, 440.0)
        self.assertAlmostEqual((x1 - x0) % DEV.drum_circumference, 0.0, places=9)


class TestBudgetBoundaryValues(unittest.TestCase):
    def test_zero_budget_accepts_only_perfect_explanation(self):
        dev = DeviceSpec("Z", 100.0, (25.0, 75.0), (150.0,), feed_direction=1)
        # 手工构造两叠各一页的完美链（k=0,1，d=150，θ=5）。
        p0 = PageObservation("z0", (0.0, 200.0),
                             tuple(Mark(p.position) for p in predict_positions(
                                 circumference=100, mark_phases=(25.0, 75.0),
                                 direction=1, spacing=150, phase=5, page_index=0,
                                 interval=(0.0, 200.0))))
        p1 = PageObservation("z1", (0.0, 200.0),
                             tuple(Mark(p.position) for p in predict_positions(
                                 circumference=100, mark_phases=(25.0, 75.0),
                                 direction=1, spacing=150, phase=5, page_index=1,
                                 interval=(0.0, 200.0))))
        a = Stack("A", (p0,))
        b = Stack("B", (p1,))
        res = verify_common_job(a, b, [dev], max_missing=0, max_extra=0)
        self.assertTrue(res.accepted, msg=res.conclusion)
        self.assertEqual(res.best.discrepancy, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
