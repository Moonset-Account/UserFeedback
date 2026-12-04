"""整数曝光倍率与“同照片共用一个倍率”的约束测试。"""

import unittest

from polarization_audit import Layer, Photo, Point, authenticate, feasible_exposures

from tests.scenario import M0, M1

LAYERS = [Layer(0, {"R": [M0]}), Layer(1, {"R": [M1]})]
ORIENT = {0: 0, 1: 0}
# 次序 (0,1)、v=(1,0)、a=(1,1)：path(0,1) 的 I=4。


def _photo(points, exp_low, exp_high, photo_id="P", clip=1000):
    return Photo(
        photo_id=photo_id,
        band="R",
        points=points,
        exposure_low=exp_low,
        exposure_high=exp_high,
        clip_low=0,
        clip_high=clip,
        default_incident=(1, 0),
        default_analyzer=(1, 1),
    )


class ExposureTest(unittest.TestCase):
    def test_exact_reading_pins_integer_exposure(self):
        # I=4，读数 12 -> e=3
        photo = _photo([Point("q", (0, 1), 12)], 1, 6)
        self.assertEqual(
            feasible_exposures(LAYERS, photo, (0, 1), ORIENT), (3,)
        )

    def test_non_integer_required_exposure_is_rejected(self):
        # I=4，读数 10 -> e=5/2 非整数 => 无解
        photo = _photo([Point("q", (0, 1), 10)], 1, 6)
        self.assertEqual(
            feasible_exposures(LAYERS, photo, (0, 1), ORIENT), ()
        )

    def test_exposure_out_of_given_range_is_rejected(self):
        # e=3 但区间只允许 [1,2] => 无解
        photo = _photo([Point("q", (0, 1), 12)], 1, 2)
        self.assertEqual(
            feasible_exposures(LAYERS, photo, (0, 1), ORIENT), ()
        )

    def test_exposure_shared_across_all_points_of_one_photo(self):
        # 两个精确点必须由同一个 e 同时解释：
        # path(0,1) I=4、读数 8 -> e=2；path(0) I=1、读数 2 -> e=2，相容。
        ok = _photo(
            [Point("q1", (0, 1), 8), Point("q2", (0,), 2)], 1, 6
        )
        self.assertEqual(feasible_exposures(LAYERS, ok, (0, 1), ORIENT), (2,))
        # 第二点改成读数 3（要求 e=3），与第一点的 e=2 冲突 => 无解。
        bad = _photo(
            [Point("q1", (0, 1), 8), Point("q2", (0,), 3)], 1, 6
        )
        self.assertEqual(feasible_exposures(LAYERS, bad, (0, 1), ORIENT), ())

    def test_each_photo_has_independent_exposure(self):
        # 两张照片各自锁死不同倍率，只要各自可行，整体仍可行。
        p1 = _photo([Point("q", (0, 1), 8)], 1, 6, photo_id="A")   # e=2
        p2 = _photo([Point("q", (0, 1), 12)], 1, 6, photo_id="B")  # e=3
        result = authenticate(LAYERS, [p1, p2])
        self.assertTrue(result.feasible)
        sol = result.feasible_solutions[0]
        self.assertEqual(sol.exposures["A"], 2)
        self.assertEqual(sol.exposures["B"], 3)

    def test_range_with_no_integer_returns_empty(self):
        # 饱和下界 e >= 1/4 但区间 [2,5] => 2..5 全部整数可行（下界非整数取 ceil）
        photo = Photo(
            photo_id="sat",
            band="R",
            points=[Point("q", (0, 1), 1)],
            exposure_low=2,
            exposure_high=5,
            clip_low=0,
            clip_high=1,  # 报告值 1 上饱和：e*4 >= 1
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        self.assertEqual(
            feasible_exposures(LAYERS, photo, (0, 1), ORIENT), (2, 3, 4, 5)
        )

    def test_fractional_boundary_rounding_is_exact(self):
        # I=4，C_hi=3：e >= 3/4，区间 [1,2] => ceil(3/4)=1 起全部可行
        photo = Photo(
            photo_id="frac",
            band="R",
            points=[Point("q", (0, 1), 3)],
            exposure_low=1,
            exposure_high=2,
            clip_low=0,
            clip_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        self.assertEqual(
            feasible_exposures(LAYERS, photo, (0, 1), ORIENT), (1, 2)
        )


if __name__ == "__main__":
    unittest.main()
