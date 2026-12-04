"""主合成场景：全部容许次序、确定/不确定膜层对、跨波段朝向枚举。"""

import unittest

from polarization_audit import (
    Observation,
    ObservationKind,
    authenticate,
    feasible_exposures,
)

from tests.scenario import build_layers, build_main_photos


class MainScenarioTest(unittest.TestCase):
    def setUp(self):
        self.layers = build_layers()
        self.photos = build_main_photos()
        self.result = authenticate(self.layers, self.photos)

    def test_two_orders_remain_admissible(self):
        self.assertTrue(self.result.feasible)
        self.assertEqual(
            set(self.result.feasible_orders),
            {(0, 2, 1), (2, 0, 1)},
        )
        # 每个可行次序对应一个朝向组合（L2 的零矩阵错误朝向必须被排除）。
        self.assertEqual(len(self.result.feasible_solutions), 2)
        for sol in self.result.feasible_solutions:
            self.assertEqual(sol.orientations[2], 0)

    def test_layer_pair_zero_two_is_undetermined_with_opposite_solutions(self):
        self.assertEqual(len(self.result.undetermined_pairs), 1)
        pair = self.result.undetermined_pairs[0]
        self.assertEqual({pair.layer_a, pair.layer_b}, {0, 2})
        order_ab = pair.solution_a_before_b.order
        order_ba = pair.solution_b_before_a.order
        self.assertIn({order_ab, order_ba}, [{(0, 2, 1), (2, 0, 1)}])
        # 两个完整解的次序确实相反（针对该膜层对），且都完整可行。
        self.assertNotEqual(order_ab, order_ba)

    def test_other_relations_are_determined(self):
        self.assertEqual(
            set(self.result.determined_relations),
            {(0, 1), (2, 1)},
        )

    def test_exposure_is_shared_per_photo_and_pinned_by_exact_points(self):
        for sol in self.result.feasible_solutions:
            # R1 两个精确点把曝光唯一锁死为 2；G1 锁死为 1。
            self.assertEqual(sol.exposures["R1"], 2)
            self.assertEqual(sol.exposures["G1"], 1)
        # R2 为饱和点：代表解取最小可行倍率，两个次序分别为 2 与 1。
        r2_exposures = {
            sol.order: sol.exposures["R2"]
            for sol in self.result.feasible_solutions
        }
        self.assertEqual(r2_exposures[(0, 2, 1)], 2)
        self.assertEqual(r2_exposures[(2, 0, 1)], 1)

    def test_saturated_photo_keeps_one_sided_integer_range_unrestored(self):
        # R2 只有一个上饱和点：约束 e*I >= C_hi=2，真实亮度不得被反推成报告值。
        photo_r2 = next(p for p in self.photos if p.photo_id == "R2")
        # 次序 (0,2,1)：全穿层 I=1 -> e >= 2
        self.assertEqual(
            feasible_exposures(
                self.layers, photo_r2, (0, 2, 1), {0: 0, 1: 0, 2: 0}
            ),
            (2, 3, 4, 5),
        )
        # 次序 (2,0,1)：全穿层 I=9 -> e >= 2/9，区间内每个整数都可行
        self.assertEqual(
            feasible_exposures(
                self.layers, photo_r2, (2, 0, 1), {0: 0, 1: 0, 2: 0}
            ),
            (1, 2, 3, 4, 5),
        )

    def test_wrong_orientation_is_rejected(self):
        # L2 取零矩阵朝向时，G1 的精确读数 16 无法由零强度解释。
        photo_g1 = next(p for p in self.photos if p.photo_id == "G1")
        choices = feasible_exposures(
            self.layers, photo_g1, (0, 2, 1), {0: 0, 1: 0, 2: 1}
        )
        self.assertEqual(choices, ())

    def test_observation_kind_is_classified_per_photo_clip(self):
        r1 = next(p for p in self.photos if p.photo_id == "R1")
        r2 = next(p for p in self.photos if p.photo_id == "R2")
        # 原始输入可以是裸有理数；按照片截幅区间重新构造后即得到分类。
        exact_obs = Observation(
            next(p for p in r1.points if p.point_id == "p01").observation,
            r1.clip_low,
            r1.clip_high,
        )
        sat_obs = Observation(
            r2.points[0].observation, r2.clip_low, r2.clip_high
        )
        self.assertEqual(exact_obs.kind, ObservationKind.EXACT)
        self.assertEqual(sat_obs.kind, ObservationKind.HIGH_SATURATED)

    def test_result_is_reproducible(self):
        again = authenticate(build_layers(), build_main_photos())
        self.assertEqual(
            [s.order for s in again.feasible_solutions],
            [s.order for s in self.result.feasible_solutions],
        )


if __name__ == "__main__":
    unittest.main()
