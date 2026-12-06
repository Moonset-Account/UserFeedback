"""模型与楼层输入校验测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publisher.model import Floor, InvalidProblem, Landmark, Problem  # noqa: E402


class TestFloor(unittest.TestCase):
    def test_from_cells_dedup_and_contains(self):
        floor = Floor.from_cells([(0, 0), (1, 0), (0, 0), (2, 2)])
        self.assertEqual(floor.cells, frozenset({(0, 0), (1, 0), (2, 2)}))
        self.assertTrue(floor.contains((1, 0)))
        self.assertFalse(floor.contains((9, 9)))
        self.assertEqual(floor.bounds(), (0, 0, 2, 2))

    def test_from_ascii_coordinate_orientation(self):
        # 3 行：第一行最北侧 y=2，'L' 在 (1,2)；第三行 y=0，'S' 在 (0,0)。
        floor = Floor.from_ascii(["#L#", "###", "S.."], wall_chars="#")
        self.assertTrue(floor.contains((1, 2)))
        self.assertFalse(floor.contains((1, 1)))  # 中间行全是墙
        self.assertTrue(floor.contains((0, 0)))
        self.assertTrue(floor.contains((1, 0)))
        self.assertTrue(floor.contains((2, 0)))
        self.assertFalse(floor.contains((0, 2)))  # 左上角是墙
        self.assertEqual(len(floor.cells), 4)

    def test_ascii_ragged_row_rejected(self):
        with self.assertRaises(InvalidProblem):
            Floor.from_ascii(["..", "..."])

    def test_empty_floor_bounds(self):
        floor = Floor.from_cells([])
        with self.assertRaises(InvalidProblem):
            floor.bounds()


def _small_problem(**overrides):
    floor = Floor.from_cells([(x, y) for x in range(3) for y in range(3)])
    params = dict(
        floor=floor,
        actual=(1, 1),
        candidates=[(1, 1), (0, 0), (2, 2)],
        k=2,
        landmarks=[Landmark(id="L", position=(2, 1), sector_width_deg=45, error_cost=1)],
    )
    params.update(overrides)
    return Problem(**params)


class TestProblemValidation(unittest.TestCase):
    def test_duplicate_candidates_dedup_preserves_order(self):
        p = _small_problem(candidates=[(1, 1), (1, 1), (0, 0), (2, 2), (0, 0)])
        self.assertEqual(p.candidates, ((1, 1), (0, 0), (2, 2)))
        self.assertEqual(p.candidate_count, 3)

    def test_coordinate_outside_floor_rejected(self):
        with self.assertRaises(InvalidProblem):
            _small_problem(candidates=[(1, 1), (9, 9)])
        with self.assertRaises(InvalidProblem):
            _small_problem(actual=(9, 9))
        with self.assertRaises(InvalidProblem):
            _small_problem(
                landmarks=[Landmark(id="L", position=(8, 8), error_cost=1)]
            )

    def test_floor_check_can_be_disabled(self):
        p = _small_problem(candidates=[(1, 1), (9, 9)], check_floor=False)
        self.assertEqual(p.candidate_count, 2)

    def test_bad_k_rejected(self):
        for bad in (0, -1, 1.5, "2"):
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidProblem):
                    _small_problem(k=bad)  # type: ignore[arg-type]

    def test_empty_candidates_rejected(self):
        with self.assertRaises(InvalidProblem):
            _small_problem(candidates=[])

    def test_duplicate_landmark_ids_rejected(self):
        with self.assertRaises(InvalidProblem):
            _small_problem(
                landmarks=[
                    Landmark(id="X", position=(0, 1)),
                    Landmark(id="X", position=(2, 1)),
                ]
            )

    def test_negative_cost_rejected(self):
        with self.assertRaises(InvalidProblem):
            Landmark(id="L", position=(0, 0), error_cost=-1)
        with self.assertRaises(InvalidProblem):
            Landmark(id="L", position=(0, 0), mute_cost=-2)
        with self.assertRaises(InvalidProblem):
            _small_problem(default_mute_cost=-0.5)

    def test_incompatible_width_rejected_at_construction(self):
        with self.assertRaises(Exception):
            Landmark(id="L", position=(0, 0), sector_width_deg=30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
