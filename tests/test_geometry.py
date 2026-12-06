"""几何层测试：精确整数射线分类、顺时针端点约定、宽度合并与交错向量。"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publisher.geometry import (  # noqa: E402
    CENTER_SECTOR,
    DEFAULT_CLOCKWISE_RAYS,
    GeometryError,
    SectorGrid,
    base_sector_index,
    bearing_vector,
    cross,
    sector_index_between,
    width_steps_from_degrees,
)


class TestExactBoundaryTable(unittest.TestCase):
    """手工核验的方向表：8 条边界射线 + 与射线交错的整数向量。"""

    # 方向向量 -> 期望的顺时针基础扇区编号（45° 网格）。
    EXPECTED = {
        # 八条预定义整数边界射线：端点归顺时针一侧，即射线 C_k 落入 S_k。
        (1, 0): 0,      # 东 C0
        (1, -1): 1,     # 东南 C1
        (0, -1): 2,     # 南 C2
        (-1, -1): 3,    # 西南 C3
        (-1, 0): 4,     # 西 C4
        (-1, 1): 5,     # 西北 C5
        (0, 1): 6,      # 北 C6
        (1, 1): 7,      # 东北 C7
        # 边界射线的整数缩放（含反向已由不同射线覆盖）必须同归属。
        (2, 0): 0,
        (5, 0): 0,
        (2, -2): 1,
        (-3, -3): 3,
        (-4, 0): 4,
        (-2, 2): 5,
        (0, 7): 6,
        (3, 3): 7,
        # 非射线整数向量，与边界射线交错（角度为近似值，仅用于构造）。
        (2, -1): 0,     # -26.6°，在东(0)与东南(-45)之间 -> S0
        (2, 1): 7,      # +26.6°，在东北(45)与东(0)之间 -> S7
        (1, -2): 1,     # -63.4°，在东南(-45)与南(-90)之间 -> S1
        (-1, -2): 2,    # -116.6°，在南(-90)与西南(-135)之间 -> S2
        (-2, -1): 3,    # -153.4°，在西南(-135)与西(±180)之间 -> S3
        (-2, 1): 4,     # +153.4°，在西(180)与西北(135)之间 -> S4
        (-1, 2): 5,     # +116.6°，在西北(135)与北(90)之间 -> S5
        (1, 2): 6,      # +63.4°，在北(90)与东北(45)之间 -> S6
        # 更大的交错样本。
        (3, 1): 7,      # 18.4° -> S7
        (3, 2): 7,      # 33.7° -> S7（仍在 45° 边界内侧）
        (2, 3): 6,      # 56.3° -> S6
        (1, 3): 6,      # 71.6° -> S6
        (-3, 1): 4,     # 161.6° -> S4
        (-1, 3): 5,     # 108.4° -> S5
        (-3, -2): 3,    # -146.3° -> S3
        (-2, -3): 2,    # -123.7° -> S2
        (1, -3): 1,     # -71.6° -> S1
        (3, -2): 0,     # -33.7° -> S0
    }

    def test_table_matches_exact_classifier(self):
        grid = SectorGrid()
        for direction, expected in self.EXPECTED.items():
            with self.subTest(direction=direction):
                self.assertEqual(grid.classify(direction), expected)
                self.assertEqual(base_sector_index(direction), expected)

    def test_zero_vector_is_center(self):
        self.assertEqual(SectorGrid().classify((0, 0)), CENTER_SECTOR)
        self.assertEqual(base_sector_index((0, 0)), CENTER_SECTOR)
        self.assertEqual(
            sector_index_between((2, 2), (2, 2), 45), CENTER_SECTOR
        )

    def test_bearing_vector_is_center_to_center(self):
        self.assertEqual(bearing_vector((1, 2), (4, 6)), (3, 4))
        self.assertEqual(bearing_vector((4, 6), (1, 2)), (-3, -4))
        with self.assertRaises(GeometryError):
            bearing_vector((1,), (2, 3))  # type: ignore[arg-type]


class TestClockwiseConventionProperties(unittest.TestCase):
    """在大范围内用独立参考与精确性质校验约定。"""

    def test_every_integer_direction_gets_one_valid_sector(self):
        for dx in range(-25, 26):
            for dy in range(-25, 26):
                if dx == 0 and dy == 0:
                    continue
                k = base_sector_index((dx, dy))
                self.assertIn(k, range(0, 8), (dx, dy, k))

    def test_boundary_parallel_vectors_go_to_clockwise_sector(self):
        # 与某条预定义射线共线（cross=0）且同向（dot>0）的向量，
        # 必须归入该射线自己编号的扇区（端点归顺时针一侧）。
        for dx in range(-20, 21):
            for dy in range(-20, 21):
                if dx == 0 and dy == 0:
                    continue
                d = (dx, dy)
                for j, ray in enumerate(DEFAULT_CLOCKWISE_RAYS):
                    if cross(ray, d) == 0 and ray[0] * dx + ray[1] * dy > 0:
                        self.assertEqual(
                            base_sector_index(d), j,
                            msg=f"边界向量 {d} 应归 C{j} 的顺时针侧扇区",
                        )
                        break

    def test_non_boundary_matches_independent_float_reference(self):
        # 独立参考：phi = 从东顺时针量的角度，k_ref = floor(phi/45)。
        # 仅对不与 8 条射线共线的向量比较（避开浮点端点争议；
        # 端点归属已由上面的精确性质测试锁定）。
        def on_boundary(d):
            return any(cross(r, d) == 0 for r in DEFAULT_CLOCKWISE_RAYS)

        checked = 0
        for dx in range(-25, 26):
            for dy in range(-25, 26):
                if dx == 0 and dy == 0:
                    continue
                d = (dx, dy)
                if on_boundary(d):
                    continue
                phi = math.degrees(math.atan2(-dy, dx)) % 360.0
                k_ref = int(math.floor(phi / 45.0))
                if k_ref == 8:  # 浮点把 360 边界推到 8 的极端情况
                    k_ref = 0
                self.assertEqual(
                    base_sector_index(d), k_ref,
                    msg=f"{d}: exact={base_sector_index(d)} float_ref={k_ref} phi={phi}",
                )
                checked += 1
        self.assertGreater(checked, 1000)


class TestWidthAggregation(unittest.TestCase):
    def test_width_steps_mapping(self):
        self.assertEqual(width_steps_from_degrees(45), 1)
        self.assertEqual(width_steps_from_degrees(90), 2)
        self.assertEqual(width_steps_from_degrees(180), 4)
        self.assertEqual(width_steps_from_degrees(360), 8)
        self.assertEqual(width_steps_from_degrees("90"), 2)

    def test_unsupported_width_rejected(self):
        for bad in (30, 60, 120, 40, 0, -45):
            with self.subTest(bad=bad):
                with self.assertRaises(GeometryError):
                    width_steps_from_degrees(bad)

    def test_merged_sector_numbering_and_endpoint_rule(self):
        grid90 = SectorGrid(width_steps=2)
        self.assertEqual(grid90.sector_count, 4)
        # 合并网格的实际端点（每 2 条基础射线）归属顺时针侧合并扇区：
        self.assertEqual(grid90.classify((1, 0)), 0)    # C0 东 -> Q0
        self.assertEqual(grid90.classify((1, -1)), 0)  # 内部基础射线 C1
        self.assertEqual(grid90.classify((0, -1)), 1)   # C2 南 -> Q1（含）
        self.assertEqual(grid90.classify((-1, 0)), 2)   # C4 西 -> Q2
        self.assertEqual(grid90.classify((0, 1)), 3)    # C6 北 -> Q3
        self.assertEqual(grid90.classify((1, 1)), 3)    # 内部 C7

        grid180 = SectorGrid(width_steps=4)
        self.assertEqual(grid180.sector_count, 2)
        self.assertEqual(grid180.classify((1, 0)), 0)   # 东含于 Q0
        self.assertEqual(grid180.classify((0, -1)), 0)  # 南
        self.assertEqual(grid180.classify((-1, 0)), 1)  # 西端点归 Q1
        self.assertEqual(grid180.classify((0, 1)), 1)   # 北

        grid360 = SectorGrid(width_steps=8)
        self.assertEqual(grid360.sector_count, 1)
        self.assertEqual(grid360.classify((-7, 3)), 0)
        self.assertEqual(grid360.classify((0, 0)), CENTER_SECTOR)

    def test_classify_equals_base_divided_by_width(self):
        for w in (1, 2, 4, 8):
            grid = SectorGrid(width_steps=w)
            for d in ((3, 1), (-2, 5), (4, -4), (-1, -3), (0, 2)):
                k = base_sector_index(d)
                self.assertEqual(grid.classify(d), k // w)

    def test_invalid_grid_construction(self):
        with self.assertRaises(GeometryError):
            SectorGrid(width_steps=3)  # 8 不能被 3 整除
        with self.assertRaises(GeometryError):
            SectorGrid(rays=((1, 0), (0, 1)), width_steps=1)  # 射线太少
        with self.assertRaises(GeometryError):
            SectorGrid(rays=((0, 0), (1, 0), (0, 1)), width_steps=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
