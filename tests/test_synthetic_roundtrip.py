"""Deterministic randomized round-trip checks on local synthetic point sets."""

import random
import unittest
from fractions import Fraction

from forensic_review import AxisMap, Point, Transform, review_point_sets
from forensic_review.review import verify_report_against_points


class SyntheticRoundTripTests(unittest.TestCase):
    def test_random_signed_maps_are_recovered_after_shuffling(self) -> None:
        rng = random.Random(20261203)
        all_maps = AxisMap.all_maps()

        for case_index in range(10):
            with self.subTest(case=case_index):
                n = rng.randint(5, 9)
                points_a = tuple(
                    Point(
                        f"L{case_index}_{index}",
                        rng.randint(-12, 12),
                        rng.randint(-12, 12),
                        rng.randint(-12, 12),
                    )
                    for index in range(n)
                )
                axis_map = all_maps[rng.randrange(len(all_maps))]
                scale = Fraction(rng.choice((1, 2)))
                translation = tuple(Fraction(rng.randint(-20, 20)) for _ in range(3))
                source_transform = Transform(axis_map, scale, translation)

                points_b_in_order = tuple(
                    Point(
                        point.label,
                        int(source_transform.apply(point)[0]),
                        int(source_transform.apply(point)[1]),
                        int(source_transform.apply(point)[2]),
                    )
                    for point in points_a
                )
                order = list(range(n))
                rng.shuffle(order)
                points_b = tuple(points_b_in_order[index] for index in order)

                report = review_point_sets(
                    points_a,
                    points_b,
                    scales=(scale, Fraction(1, 2)),
                    tolerances=(0, 0, 0),
                    required_matches=n,
                )
                problems = verify_report_against_points(report, points_a, points_b)
                self.assertEqual(problems, [])

                target_result = getattr(report, axis_map.chirality)
                self.assertEqual(target_result.matched_count, n)
                self.assertEqual(target_result.total_absolute_error, 0)
                self.assertEqual(len(target_result.matches), n)

                # All labels are unique in this fixture, so a full one-to-one
                # result must contain every source and target landmark.
                self.assertEqual(
                    {m.label for m in target_result.matches},
                    {p.label for p in points_a},
                )
                self.assertEqual(
                    {m.b_index for m in target_result.matches},
                    set(range(n)),
                )


if __name__ == "__main__":
    unittest.main()
