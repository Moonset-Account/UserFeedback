"""Tests for exact geometry primitives and the bipartite matcher."""

import json
import unittest
from fractions import Fraction

from forensic_review import AxisMap, Point, Transform, as_fraction
from forensic_review.matching import hopcroft_karp


class FractionConversionTests(unittest.TestCase):
    def test_rational_specifications_are_exact(self) -> None:
        self.assertEqual(as_fraction("3/2"), Fraction(3, 2))
        self.assertEqual(as_fraction("1.5"), Fraction(3, 2))
        self.assertEqual(as_fraction(2), Fraction(2))
        self.assertEqual(as_fraction(Fraction(4, 6)), Fraction(2, 3))

    def test_invalid_rational(self) -> None:
        with self.assertRaises(ValueError):
            as_fraction("not-a-rational")


class AxisMapTests(unittest.TestCase):
    def test_calibration_space_has_48_maps_split_by_handedness(self) -> None:
        maps = AxisMap.all_maps()
        self.assertEqual(len(maps), 48)
        self.assertEqual(len(set(maps)), 48)
        self.assertEqual(sum(m.determinant == 1 for m in maps), 24)
        self.assertEqual(sum(m.determinant == -1 for m in maps), 24)
        self.assertTrue(all(m.chirality in ("preserved", "mirrored") for m in maps))

    def test_determinant_for_swap_and_sign_combinations(self) -> None:
        # Swapping x and y is itself orientation reversing.
        swap = AxisMap((1, 0, 2), (1, 1, 1))
        self.assertEqual(swap.determinant, -1)
        self.assertEqual(swap.chirality, "mirrored")

        # One additional sign reversal restores determinant +1.
        swap_and_flip = AxisMap((1, 0, 2), (1, -1, 1))
        self.assertEqual(swap_and_flip.determinant, 1)
        self.assertEqual(swap_and_flip.chirality, "preserved")

        # Flipping the normal axis of an identity permutation changes class.
        normal_flip = AxisMap((0, 1, 2), (-1, 1, -1))
        self.assertEqual(normal_flip.determinant, 1)
        planar_mirror = AxisMap((0, 1, 2), (-1, 1, 1))
        self.assertEqual(planar_mirror.determinant, -1)

    def test_invalid_permutation_and_signs(self) -> None:
        with self.assertRaises(ValueError):
            AxisMap((0, 0, 2), (1, 1, 1))
        with self.assertRaises(ValueError):
            AxisMap((0, 1, 2), (1, 2, 1))


class TransformTests(unittest.TestCase):
    def test_rational_signed_axis_transform_is_recomputable(self) -> None:
        source = Point("L", 2, 4, 6)
        transform = Transform(
            axis_map=AxisMap((1, 0, 2), (-1, 1, 1)),
            scale=Fraction(3, 2),
            translation=(1, 2, 3),
        )
        # output x = -(3/2)*source_y + 1 = -5
        # output y =  (3/2)*source_x + 2 = 5
        # output z =  (3/2)*source_z + 3 = 12
        self.assertEqual(transform.apply(source), (Fraction(-5), Fraction(5), Fraction(12)))

        target = Point("L", -5, 5, 12)
        self.assertEqual(transform.residuals(source, target), (Fraction(0),) * 3)
        self.assertEqual(transform.absolute_residuals(source, target), (Fraction(0),) * 3)
        self.assertTrue(transform.recompute_check(source, target, (0, 0, 0)))
        self.assertFalse(transform.recompute_check(source, Point("L", -4, 5, 12), (0, 0, 0)))

    def test_transform_serialization_round_trip(self) -> None:
        transform = Transform(
            axis_map=AxisMap((2, 0, 1), (1, -1, 1)),
            scale="2/3",
            translation=("-1/2", 3, 0),
        )
        data = transform.to_dict()
        encoded = json.dumps(data)
        restored = Transform.from_dict(json.loads(encoded))
        self.assertEqual(restored, transform)
        self.assertEqual(restored.scale, Fraction(2, 3))
        self.assertEqual(restored.translation[0], Fraction(-1, 2))


class HopcroftKarpTests(unittest.TestCase):
    def test_perfect_matching(self) -> None:
        pair_left, pair_right = hopcroft_karp([[0, 1], [0, 1], [2]], 3)
        self.assertEqual(sorted(v for v in pair_left if v != -1), [0, 1, 2])
        self.assertEqual(sum(v != -1 for v in pair_right), 3)

    def test_rematching_uses_alternating_path(self) -> None:
        # Left 0 only accepts right 0; left 1 accepts right 0 or 1.
        pair_left, pair_right = hopcroft_karp([[0], [0, 1]], 2)
        self.assertEqual(len([v for v in pair_left if v != -1]), 2)
        self.assertEqual(pair_right[1], 1)
        self.assertIn(pair_right[0], (0, 1))


if __name__ == "__main__":
    unittest.main()
