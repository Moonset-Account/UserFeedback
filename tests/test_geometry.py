"""几何公式与圆周运算的单元测试。"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution.geometry import (  # noqa: E402
    circular_distance,
    circular_mean,
    implied_phase,
    mod_circle,
    predict_positions,
)


class TestCircle(unittest.TestCase):
    def test_mod_circle_wraps(self):
        self.assertAlmostEqual(mod_circle(205.0, 200.0), 5.0)
        self.assertAlmostEqual(mod_circle(-10.0, 200.0), 190.0)
        self.assertAlmostEqual(mod_circle(400.0, 200.0), 0.0)

    def test_circular_distance(self):
        self.assertAlmostEqual(circular_distance(199.0, 1.0, 200.0), 2.0)
        self.assertAlmostEqual(circular_distance(0.0, 100.0, 200.0), 100.0)
        self.assertAlmostEqual(circular_distance(0.0, 150.0, 200.0), 50.0)

    def test_circular_mean_handles_wrap(self):
        theta = circular_mean([199.0, 1.0], 200.0)
        # 均值在 0/200 接缝处可能表示为 199.9999...，按圆周距离判定。
        self.assertLess(circular_distance(theta, 0.0, 200.0), 1e-9)
        self.assertIsNone(circular_mean([], 200.0))


class TestPredictFormula(unittest.TestCase):
    def _roundtrip_phase_identity(self, c, phis, s, d, theta, k, lo, hi):
        preds = predict_positions(
            circumference=c,
            mark_phases=phis,
            direction=s,
            spacing=d,
            phase=theta,
            page_index=k,
            interval=(lo, hi),
        )
        self.assertTrue(preds)
        for p in preds:
            # 核心不变量：θ + s*(k*d + y) ≡ φ (mod C)
            lhs = mod_circle(theta + s * (k * d + p.position), c)
            self.assertAlmostEqual(lhs, p.phase, places=9, msg=str(p))
            # 反推投票必须回到 θ（无噪声）
            vote = implied_phase(p.position, k, s, d, p.phase, c)
            self.assertAlmostEqual(circular_distance(vote, mod_circle(theta, c), c), 0.0, places=9)
            self.assertTrue(lo - 1e-7 <= p.position <= hi + 1e-7)

    def test_identity_forward(self):
        self._roundtrip_phase_identity(200.0, (35.0, 120.0), 1, 300.0, 12.5, 3, 0.0, 297.0)

    def test_identity_reverse(self):
        self._roundtrip_phase_identity(240.0, (60.0, 180.0), -1, 297.0, 77.0, 2, 0.0, 300.0)

    def test_window_endpoints_are_inclusive(self):
        # C=200, φ=50, s=+1, d=300, θ=10, k=0 -> y = 40 + 200n -> 40, 240
        preds = predict_positions(
            circumference=200.0,
            mark_phases=(50.0,),
            direction=1,
            spacing=300.0,
            phase=10.0,
            page_index=0,
            interval=(40.0, 240.0),
        )
        positions = sorted(p.position for p in preds)
        self.assertEqual(len(positions), 2)
        self.assertAlmostEqual(positions[0], 40.0, places=9)
        self.assertAlmostEqual(positions[1], 240.0, places=9)

    def test_outside_window_omitted_even_if_one_period_away(self):
        # 窗口只覆盖 y∈[0,100]：只有 y=40 的一次出现可见，y=240 在窗外。
        preds = predict_positions(
            circumference=200.0,
            mark_phases=(50.0,),
            direction=1,
            spacing=300.0,
            phase=10.0,
            page_index=0,
            interval=(0.0, 100.0),
        )
        positions = [p.position for p in preds]
        self.assertEqual(positions, [40.0])

    def test_reverse_direction_mirrors_positions(self):
        fwd = predict_positions(
            circumference=200.0, mark_phases=(50.0,), direction=1,
            spacing=300.0, phase=10.0, page_index=0, interval=(0.0, 400.0),
        )
        rev = predict_positions(
            circumference=200.0, mark_phases=(50.0,), direction=-1,
            spacing=300.0, phase=10.0, page_index=0, interval=(0.0, 400.0),
        )
        # s=-1: y = -(50 + nC - 10) = -40 - 200n；窗内为 160, 360（n=-1,-2）
        self.assertAlmostEqual(min(rev, key=lambda p: p.position).position, 160.0, places=9)
        self.assertNotEqual(
            sorted(p.position for p in fwd), sorted(p.position for p in rev)
        )

    def test_invalid_args(self):
        with self.assertRaises(ValueError):
            predict_positions(
                circumference=0, mark_phases=(1.0,), direction=1,
                spacing=10.0, phase=0.0, page_index=0, interval=(0.0, 10.0),
            )
        with self.assertRaises(ValueError):
            predict_positions(
                circumference=100, mark_phases=(1.0,), direction=2,
                spacing=10.0, phase=0.0, page_index=0, interval=(0.0, 10.0),
            )
        self.assertEqual(
            predict_positions(
                circumference=100, mark_phases=(1.0,), direction=1,
                spacing=10.0, phase=0.0, page_index=0, interval=None,
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
