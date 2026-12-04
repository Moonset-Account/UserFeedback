"""输入校验、无解场景与交错穿层路径的测试。"""

import unittest

from polarization_audit import (
    Layer,
    Photo,
    Point,
    authenticate,
    feasible_exposures,
)

from tests.scenario import M0, M1, build_layers


class ValidationTest(unittest.TestCase):
    def _good_photo(self):
        return Photo(
            photo_id="P",
            band="R",
            points=[Point("q", (0,), 1)],
            exposure_low=1,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )

    def test_duplicate_layer_ids_rejected(self):
        layers = [Layer(0, {"R": [M0]}), Layer(0, {"R": [M1]})]
        with self.assertRaises(ValueError):
            authenticate(layers, [self._good_photo()])

    def test_missing_band_matrix_rejected(self):
        layer = Layer(0, {"G": [M0]})
        with self.assertRaises(ValueError):
            authenticate([layer], [self._good_photo()])

    def test_orientation_counts_may_differ_across_bands(self):
        # R 波段 1 个候选、G 波段 2 个候选是合法的：全局枚举取并集，
        # 序号 1 在 R 波段求值时被判为不可行，而非在校验阶段报错。
        layer = Layer(0, {"R": [M0], "G": [M0, M1]})
        photo_r = Photo(
            photo_id="R",
            band="R",
            points=[Point("q", (0,), 1)],
            exposure_low=1,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        photo_g = Photo(
            photo_id="G",
            band="G",
            points=[Point("q", (0,), 1)],
            exposure_low=1,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        result = authenticate([layer], [photo_r, photo_g])
        self.assertTrue(result.feasible)
        # 只有朝向 0 能同时通过两个波段；朝向 1 在 R 波段无候选矩阵。
        self.assertEqual(len(result.feasible_solutions), 1)
        self.assertEqual(result.feasible_solutions[0].orientations[0], 0)

    def test_out_of_range_orientation_index_raises_in_public_api(self):
        layer = Layer(0, {"R": [M0]})
        with self.assertRaises(ValueError):
            from polarization_audit import reading_intensity

            reading_intensity(
                [layer], (0,), [0], (1, 0), (1, 1), "R", {0: 3}
            )

    def test_unknown_layer_in_path_rejected(self):
        layers = [Layer(0, {"R": [M0]})]
        photo = Photo(
            photo_id="P",
            band="R",
            points=[Point("q", (0, 9), 1)],
            exposure_low=1,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        with self.assertRaises(ValueError):
            authenticate(layers, [photo])

    def test_non_integer_exposure_bounds_rejected(self):
        photo = Photo(
            photo_id="P",
            band="R",
            points=[Point("q", (0,), 1)],
            exposure_low=1.0,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        with self.assertRaises(ValueError):
            authenticate([Layer(0, {"R": [M0]})], [photo])

    def test_missing_vectors_rejected(self):
        photo = Photo(
            photo_id="P",
            band="R",
            points=[Point("q", (0,), 1)],
            exposure_low=1,
            exposure_high=3,
        )
        with self.assertRaises(ValueError):
            authenticate([Layer(0, {"R": [M0]})], [photo])

    def test_bad_matrix_shape_rejected(self):
        with self.assertRaises(ValueError):
            Layer(0, {"R": [[(1, 2, 3)]]}).normalized(("R",))

    def test_duplicate_point_ids_rejected(self):
        photo = Photo(
            photo_id="P",
            band="R",
            points=[
                Point("q", (0,), 1),
                Point("q", (0,), 1),
            ],
            exposure_low=1,
            exposure_high=3,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        with self.assertRaises(ValueError):
            authenticate([Layer(0, {"R": [M0]})], [photo])


class NoSolutionTest(unittest.TestCase):
    def test_infeasible_when_no_order_matches_exact_reading(self):
        layers = build_layers()
        # 全穿层精确读数 99：任何次序的 I ∈ {0,1,4,9}，无整数 e ∈ [1,3] 可命中。
        photo = Photo(
            photo_id="P",
            band="R",
            points=[Point("full", (0, 1, 2), 99)],
            exposure_low=1,
            exposure_high=3,
            clip_low=0,
            clip_high=100,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        result = authenticate(layers, [photo])
        self.assertFalse(result.feasible)
        self.assertEqual(result.feasible_orders, ())
        self.assertEqual(result.feasible_solutions, ())
        self.assertEqual(result.determined_relations, ())
        self.assertEqual(result.undetermined_pairs, ())

    def test_conflicting_points_within_one_photo_yield_no_solution(self):
        layers = build_layers()
        # 同一张照片的两个精确点要求同一个 e 取两个不同值 => 无解。
        # path(0,1) I=4 读数 8 -> e=2；path(0) I=1 读数 3 -> e=3。
        photo = Photo(
            photo_id="A",
            band="R",
            points=[
                Point("p01", (0, 1), 8),
                Point("p0", (0,), 3),
            ],
            exposure_low=1,
            exposure_high=5,
            clip_low=0,
            clip_high=100,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        result = authenticate(layers, [photo])
        self.assertFalse(result.feasible)
        self.assertEqual(result.feasible_orders, ())


class InterleavingPathTest(unittest.TestCase):
    """交错情况：不同点穿过不同层子集，全局次序必须同时满足所有子集。"""

    def test_subset_observations_jointly_pin_global_order(self):
        layers = build_layers()
        orient = {0: 0, 1: 0, 2: 0}
        base = dict(
            exposure_low=1,
            exposure_high=5,
            clip_low=0,
            clip_high=100,
            default_incident=(1, 0),
            default_analyzer=(1, 1),
        )
        # 子路径 (0,1)：I=4 的次序有 012/021/201；读数 8 -> e=2
        photo_a = Photo(
            photo_id="A", band="R",
            points=[Point("p01", (0, 1), 8)],
            **base,
        )
        # 子路径 (1,2)：I=1 的次序有 021/102/201/210；读数 2 -> e=2
        photo_b = Photo(
            photo_id="B", band="R",
            points=[Point("p12", (1, 2), 2)],
            **base,
        )
        result = authenticate(layers, [photo_a, photo_b])
        # 交集只有 021 与 201。
        self.assertEqual(set(result.feasible_orders), {(0, 2, 1), (2, 0, 1)})

        # 再加一个全穿层点（I=9 仅 201 满足 e=2 -> 读数 18）即可唯一化。
        photo_c = Photo(
            photo_id="C", band="R",
            points=[Point("full", (0, 1, 2), 18)],
            **base,
        )
        unique = authenticate(layers, [photo_a, photo_b, photo_c])
        self.assertEqual(unique.feasible_orders, ((2, 0, 1),))
        self.assertEqual(unique.undetermined_pairs, ())
        # 全部三个膜层对的先后关系都被唯一确定。
        self.assertEqual(
            set(unique.determined_relations),
            {(2, 0), (2, 1), (0, 1)},
        )
        # 直接核对被排除次序确实不可行。
        self.assertEqual(
            feasible_exposures(layers, photo_c, (0, 2, 1), orient), ()
        )

    def test_per_point_vectors_override_photo_defaults(self):
        layers = build_layers()
        photo = Photo(
            photo_id="P",
            band="R",
            points=[
                Point("p0", (0,), 1, incident=(1, 0), analyzer=(1, 1)),
                Point("p1", (1,), 16, incident=(1, 0), analyzer=(1, 1)),
            ],
            exposure_low=1,
            exposure_high=4,
            clip_low=0,
            clip_high=100,
        )
        # I(L0)=1 -> e=1；I(L1)=4 -> e=4，同一照片必须共用 e => 无解。
        result = authenticate(layers, [photo])
        self.assertFalse(result.feasible)


if __name__ == "__main__":
    unittest.main()
