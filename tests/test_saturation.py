"""饱和 / 截幅语义测试：单侧约束、边界分类、禁止反推唯一亮度。"""

import unittest
from fractions import Fraction

from polarization_audit import (
    Layer,
    Observation,
    ObservationKind,
    Photo,
    Point,
    authenticate,
    feasible_exposures,
)

from tests.scenario import M0, M1, build_layers


def _photo(points, clip_low=0, clip_high=10, exp_low=1, exp_high=6, photo_id="P"):
    return Photo(
        photo_id=photo_id,
        band="R",
        points=points,
        exposure_low=exp_low,
        exposure_high=exp_high,
        clip_low=clip_low,
        clip_high=clip_high,
        default_incident=(1, 0),
        default_analyzer=(1, 1),
    )


class ObservationClassificationTest(unittest.TestCase):
    def test_interior_is_exact(self):
        obs = Observation(5, 0, 10)
        self.assertEqual(obs.kind, ObservationKind.EXACT)

    def test_endpoint_values_are_saturated(self):
        # 恰等于截幅端点即视为截断，不能当作精确等式。
        self.assertEqual(
            Observation(10, 0, 10).kind, ObservationKind.HIGH_SATURATED
        )
        self.assertEqual(
            Observation(0, 0, 10).kind, ObservationKind.LOW_SATURATED
        )
        # 越过端点同样按饱和处理。
        self.assertEqual(
            Observation(12, 0, 10).kind, ObservationKind.HIGH_SATURATED
        )

    def test_rational_clip_bounds(self):
        obs = Observation(Fraction(1, 2), Fraction(1, 3), Fraction(3, 2))
        self.assertEqual(obs.kind, ObservationKind.EXACT)
        self.assertEqual(
            Observation(Fraction(1, 3), Fraction(1, 3), Fraction(3, 2)).kind,
            ObservationKind.LOW_SATURATED,
        )


class HighSaturationTest(unittest.TestCase):
    def setUp(self):
        self.layers = build_layers()
        self.orient = {0: 0, 1: 0, 2: 0}

    def test_high_saturation_is_only_a_lower_bound(self):
        # clip [0,2]：报告值 2 被分类为上饱和。
        # 次序 021 全穿层 I=1，要求 e >= 2/1 = 2。
        photo = _photo(
            [Point("sat", (0, 1, 2), 2)],
            clip_low=0,
            clip_high=2,
            exp_low=1,
            exp_high=5,
        )
        self.assertEqual(
            feasible_exposures(self.layers, photo, (0, 2, 1), self.orient),
            (2, 3, 4, 5),
        )

    def test_saturation_does_not_pin_unique_brightness(self):
        # 同一张饱和照片，两个次序给出的真实强度 1 与 9 都被容许，
        # 即报告值 2 没有被还原成某个唯一亮度。
        photo = _photo(
            [Point("sat", (0, 1, 2), 2)],
            clip_low=0,
            clip_high=2,
            exp_low=1,
            exp_high=5,
        )
        self.assertTrue(feasible_exposures(self.layers, photo, (0, 2, 1), self.orient))
        self.assertTrue(feasible_exposures(self.layers, photo, (2, 0, 1), self.orient))


class LowSaturationTest(unittest.TestCase):
    def setUp(self):
        self.layers = build_layers()
        self.orient = {0: 0, 1: 0, 2: 0}

    def test_low_saturation_is_only_an_upper_bound(self):
        # clip [0,3]：报告值 3 视为下饱和，约束 e*I <= 3。
        # 次序 021 全穿层 I=1 -> e <= 3。
        photo = _photo(
            [Point("dark", (0, 1, 2), 3)],
            clip_low=3,
            clip_high=100,
            exp_low=1,
            exp_high=6,
        )
        self.assertEqual(
            feasible_exposures(self.layers, photo, (0, 2, 1), self.orient),
            (1, 2, 3),
        )

    def test_low_saturation_can_kill_an_order(self):
        # I=9 的次序（201）在 e>=1 时 e*I >= 9 > 3 -> 被排除。
        photo = _photo(
            [Point("dark", (0, 1, 2), 3)],
            clip_low=3,
            clip_high=100,
            exp_low=1,
            exp_high=6,
        )
        self.assertEqual(
            feasible_exposures(self.layers, photo, (2, 0, 1), self.orient),
            (),
        )
        result = authenticate(self.layers, [photo])
        self.assertTrue(result.feasible)
        self.assertNotIn((2, 0, 1), result.feasible_orders)


class ZeroIntensityTest(unittest.TestCase):
    def test_zero_intensity_accepts_low_saturation_only(self):
        # 单膜层 L0 + 分析片 (0,1)：标量恒为 0 -> I=0。
        layer = Layer(0, {"R": [M0]})
        photo_low = Photo(
            photo_id="lo",
            band="R",
            points=[Point("z", [0], 0)],
            exposure_low=1,
            exposure_high=3,
            clip_low=0,
            clip_high=10,
            default_incident=(1, 0),
            default_analyzer=(0, 1),
        )
        self.assertEqual(
            feasible_exposures([layer], photo_low, (0,), {0: 0}), (1, 2, 3)
        )
        # 同样零强度却报告上饱和/正精确读数 => 无解。
        photo_high = Photo(
            photo_id="hi",
            band="R",
            points=[Point("z", [0], 10)],
            exposure_low=1,
            exposure_high=3,
            clip_low=0,
            clip_high=10,
            default_incident=(1, 0),
            default_analyzer=(0, 1),
        )
        self.assertEqual(
            feasible_exposures([layer], photo_high, (0,), {0: 0}), ()
        )


class TwoLayerSaturationChainTest(unittest.TestCase):
    def test_identical_saturation_report_admits_both_orders(self):
        # 两层膜：次序 (0,1) 时 I=4，次序 (1,0) 时 I=9（见正向模型测试）。
        layers = [Layer(0, {"R": [M0]}), Layer(1, {"R": [M1]})]
        photo = _photo(
            [Point("sat", (0, 1), 2)],
            clip_low=0,
            clip_high=2,
            exp_low=1,
            exp_high=4,
        )
        # I=4：e >= 2/4=1/2 -> 全部整数可行；I=9：e >= 2/9 -> 全部整数可行。
        self.assertTrue(feasible_exposures(layers, photo, (0, 1), {0: 0, 1: 0}))
        self.assertTrue(feasible_exposures(layers, photo, (1, 0), {0: 0, 1: 0}))
        result = authenticate(layers, [photo])
        self.assertEqual(
            set(result.feasible_orders), {(0, 1), (1, 0)}
        )
        self.assertEqual(len(result.undetermined_pairs), 1)


if __name__ == "__main__":
    unittest.main()
