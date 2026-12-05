"""Unit tests for shadow_forensics, using only synthetic local data."""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shadow_forensics import (  # noqa: E402
    AngleInterval,
    PhotoObservation,
    StartCandidate,
    SunSample,
    find_start_candidates,
    intersect_offset_arcs,
)

DAY = date(2024, 6, 1)
DAY2 = date(2024, 6, 2)


def sun_series(minutes, altitude=45.0, azimuth=100.0):
    """Build synthetic per-minute sun samples.

    ``altitude``/``azimuth`` may be constants or callables of the minute.
    """
    samples = []
    for m in minutes:
        alt = altitude(m) if callable(altitude) else altitude
        az = azimuth(m) if callable(azimuth) else azimuth
        samples.append(SunSample(minute=m, altitude=alt, azimuth=az % 360.0))
    return samples


class AngleIntervalTest(unittest.TestCase):
    def test_plain_interval_contains(self):
        iv = AngleInterval(10.0, 20.0)
        self.assertFalse(iv.wraps)
        self.assertTrue(iv.contains(15.0))
        self.assertTrue(iv.contains(10.0))
        self.assertTrue(iv.contains(20.0))
        self.assertFalse(iv.contains(25.0))

    def test_wrapping_interval_matches_both_sides_of_north(self):
        iv = AngleInterval(350.0, 10.0)
        self.assertTrue(iv.wraps)
        self.assertTrue(iv.contains(355.0))
        self.assertTrue(iv.contains(0.0))
        self.assertTrue(iv.contains(5.0))
        self.assertTrue(iv.contains(370.0))  # normalised to 10
        self.assertFalse(iv.contains(180.0))
        self.assertFalse(iv.contains(30.0))

    def test_full_circle_contains_everything(self):
        iv = AngleInterval(0.0, 360.0)
        self.assertTrue(iv.contains(0.0))
        self.assertTrue(iv.contains(123.4))
        self.assertTrue(iv.contains(359.9))


class IntersectOffsetArcsTest(unittest.TestCase):
    def test_empty_arc_list_is_full_circle(self):
        (iv,) = intersect_offset_arcs([])
        self.assertTrue(iv.contains(0.0))
        self.assertTrue(iv.contains(200.0))

    def test_disjoint_arcs_give_empty(self):
        self.assertEqual(intersect_offset_arcs([(30.0, 2.0), (80.0, 2.0)]), ())

    def test_intersection_narrows(self):
        (iv,) = intersect_offset_arcs([(30.0, 2.0), (32.1, 2.0)])
        self.assertAlmostEqual(iv.start, 30.1)
        self.assertAlmostEqual(iv.end, 32.0)

    def test_wrapping_arc_survives(self):
        (iv,) = intersect_offset_arcs([(359.0, 3.0)])
        self.assertTrue(iv.wraps)
        self.assertAlmostEqual(iv.start, 356.0)
        self.assertAlmostEqual(iv.end, 2.0)

    def test_two_wide_arcs_give_two_disjoint_intervals(self):
        ivs = intersect_offset_arcs([(315.0, 135.0), (135.0, 135.0)])
        self.assertEqual(len(ivs), 2)
        self.assertAlmostEqual(ivs[0].start, 0.0)
        self.assertAlmostEqual(ivs[0].end, 90.0)
        self.assertAlmostEqual(ivs[1].start, 180.0)
        self.assertAlmostEqual(ivs[1].end, 270.0)

    def test_negative_half_width_rejected(self):
        with self.assertRaises(ValueError):
            intersect_offset_arcs([(10.0, -1.0)])


class FindStartCandidatesTest(unittest.TestCase):
    def test_single_photo_recovers_offset_interval(self):
        sun = sun_series(
            range(600, 620),
            altitude=45.0,
            azimuth=lambda m: 200.0 + 0.5 * (m - 600),
        )
        # True capture minute 610, true shared offset 30 deg.
        measured = (200.0 + 0.5 * 10 + 180.0 - 30.0) % 360.0  # 355.0
        photos = [PhotoObservation(0, measured)]
        result = find_start_candidates(2.0, 2.0, 2.0, {DAY: sun}, photos)
        self.assertEqual(len(result[DAY]), 20)  # every given minute stays possible
        by_minute = {c.minute: c for c in result[DAY]}
        self.assertIsInstance(by_minute[610], StartCandidate)
        (iv,) = by_minute[610].offset_intervals
        self.assertAlmostEqual(iv.start, 28.0)
        self.assertAlmostEqual(iv.end, 32.0)
        self.assertTrue(iv.contains(30.0))
        self.assertFalse(iv.contains(35.0))
        # A different minute carries the correspondingly shifted offset.
        (iv0,) = by_minute[600].offset_intervals
        self.assertAlmostEqual(iv0.start, 23.0)
        self.assertAlmostEqual(iv0.end, 27.0)

    def test_shared_offset_must_fit_all_photos(self):
        sun = sun_series(range(600, 620), altitude=45.0, azimuth=100.0)
        # Photo directions inconsistent under any single shared offset.
        photos = [PhotoObservation(0, 250.0), PhotoObservation(10, 200.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        self.assertEqual(result[DAY], [])
        # Consistent pair: centres 30.0 and 32.1 -> intersection [30.1, 32.0].
        photos = [PhotoObservation(0, 250.0), PhotoObservation(10, 247.9)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        self.assertEqual([c.minute for c in result[DAY]], list(range(600, 610)))
        (iv,) = result[DAY][0].offset_intervals
        self.assertAlmostEqual(iv.start, 30.1)
        self.assertAlmostEqual(iv.end, 32.0)

    def test_offset_interval_wraps_across_north(self):
        sun = [SunSample(600, 45.0, 0.0)]
        measured = (0.0 + 180.0 - 359.0) % 360.0  # 181.0 -> centre 359
        photos = [PhotoObservation(0, measured)]
        result = find_start_candidates(1.0, 1.0, 3.0, {DAY: sun}, photos)
        (iv,) = result[DAY][0].offset_intervals
        self.assertTrue(iv.wraps)
        self.assertAlmostEqual(iv.start, 356.0)
        self.assertAlmostEqual(iv.end, 2.0)
        self.assertTrue(iv.contains(359.0))
        self.assertTrue(iv.contains(0.5))
        self.assertFalse(iv.contains(180.0))
        self.assertFalse(iv.contains(10.0))

    def test_mutually_exclusive_intervals_kept_separately(self):
        sun = [SunSample(600, 45.0, 0.0), SunSample(605, 45.0, 0.0)]
        # Centres 315 and 135 with tolerance 135 -> arcs overlap on both
        # sides of the circle, leaving two disjoint offset intervals.
        photos = [PhotoObservation(0, 225.0), PhotoObservation(5, 45.0)]
        result = find_start_candidates(1.0, 1.0, 135.0, {DAY: sun}, photos)
        self.assertEqual(len(result[DAY]), 1)
        ivs = result[DAY][0].offset_intervals
        self.assertEqual(len(ivs), 2)
        self.assertAlmostEqual(ivs[0].start, 0.0)
        self.assertAlmostEqual(ivs[0].end, 90.0)
        self.assertAlmostEqual(ivs[1].start, 180.0)
        self.assertAlmostEqual(ivs[1].end, 270.0)
        self.assertTrue(ivs[0].contains(45.0))
        self.assertTrue(ivs[1].contains(225.0))
        self.assertFalse(any(iv.contains(135.0) for iv in ivs))

    def test_sun_below_horizon_gives_no_shadow(self):
        sun = sun_series(
            range(600, 620),
            altitude=lambda m: -2.0 if m == 610 else 45.0,
            azimuth=100.0,
        )
        photos = [PhotoObservation(0, 250.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        minutes = [c.minute for c in result[DAY]]
        self.assertEqual(len(minutes), 19)
        self.assertNotIn(610, minutes)
        # A later photo of the set falling into the dark minute 610 also
        # disqualifies the corresponding start minute (600 + 10 = 610).
        photos = [PhotoObservation(0, 250.0), PhotoObservation(10, 250.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        minutes = [c.minute for c in result[DAY]]
        self.assertEqual(minutes, list(range(601, 610)))

    def test_shadow_length_filters_altitude(self):
        sun = sun_series(range(600, 605), altitude=46.0, azimuth=100.0)
        photos = [PhotoObservation(0, 250.0)]
        # Implied altitude is 45 deg; default tolerance 0.5 rejects 46 deg.
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        self.assertEqual(result[DAY], [])
        result = find_start_candidates(
            1.0, 1.0, 2.0, {DAY: sun}, photos, altitude_tolerance=1.5
        )
        self.assertEqual(len(result[DAY]), 5)

    def test_missing_minute_rejects_candidate(self):
        sun = sun_series(range(600, 606), altitude=45.0, azimuth=100.0)
        photos = [PhotoObservation(0, 250.0), PhotoObservation(10, 250.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        self.assertEqual(result[DAY], [])

    def test_only_given_whole_minutes_are_checked(self):
        sun = sun_series([600, 605, 610, 615], altitude=45.0, azimuth=100.0)
        photos = [PhotoObservation(0, 250.0), PhotoObservation(5, 250.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        self.assertEqual([c.minute for c in result[DAY]], [600, 605, 610])

    def test_measured_direction_normalised_modulo_360(self):
        sun = [SunSample(600, 45.0, 100.0)]
        photos = [PhotoObservation(0, 370.0)]  # same as 10 deg
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        (iv,) = result[DAY][0].offset_intervals
        self.assertAlmostEqual(iv.start, 268.0)
        self.assertAlmostEqual(iv.end, 272.0)
        self.assertTrue(iv.contains(270.0))

    def test_dates_are_evaluated_independently(self):
        sun_a = sun_series([600], altitude=45.0, azimuth=100.0)
        sun_b = sun_series([600], altitude=45.0, azimuth=200.0)
        photos = [PhotoObservation(0, 250.0)]
        result = find_start_candidates(
            1.0, 1.0, 2.0, {DAY: sun_a, DAY2: sun_b}, photos
        )
        self.assertEqual(set(result), {DAY, DAY2})
        self.assertTrue(result[DAY][0].offset_intervals[0].contains(30.0))
        self.assertTrue(result[DAY2][0].offset_intervals[0].contains(130.0))

    def test_result_ordered_by_minute(self):
        sun = sun_series(range(600, 610), altitude=45.0, azimuth=100.0)
        photos = [PhotoObservation(0, 250.0)]
        result = find_start_candidates(1.0, 1.0, 2.0, {DAY: sun}, photos)
        minutes = [c.minute for c in result[DAY]]
        self.assertEqual(minutes, sorted(minutes))


class InputValidationTest(unittest.TestCase):
    def setUp(self):
        self.sun = sun_series([600], altitude=45.0, azimuth=100.0)
        self.photos = [PhotoObservation(0, 250.0)]

    def test_invalid_geometry_and_tolerances(self):
        with self.assertRaises(ValueError):
            find_start_candidates(0.0, 1.0, 2.0, {DAY: self.sun}, self.photos)
        with self.assertRaises(ValueError):
            find_start_candidates(1.0, -1.0, 2.0, {DAY: self.sun}, self.photos)
        with self.assertRaises(ValueError):
            find_start_candidates(1.0, 1.0, -0.5, {DAY: self.sun}, self.photos)
        with self.assertRaises(ValueError):
            find_start_candidates(
                1.0, 1.0, 2.0, {DAY: self.sun}, self.photos,
                altitude_tolerance=-1.0,
            )

    def test_invalid_photo_sets(self):
        with self.assertRaises(ValueError):
            find_start_candidates(1.0, 1.0, 2.0, {DAY: self.sun}, [])
        with self.assertRaises(ValueError):
            find_start_candidates(
                1.0, 1.0, 2.0, {DAY: self.sun},
                [PhotoObservation(-1, 250.0)],
            )
        with self.assertRaises(ValueError):
            find_start_candidates(
                1.0, 1.0, 2.0, {DAY: self.sun},
                [PhotoObservation(0, 250.0), PhotoObservation(0, 251.0)],
            )

    def test_invalid_sun_catalogue(self):
        with self.assertRaises(ValueError):
            find_start_candidates(
                1.0, 1.0, 2.0, {DAY: [SunSample(1440, 45.0, 100.0)]}, self.photos
            )
        with self.assertRaises(ValueError):
            find_start_candidates(
                1.0, 1.0, 2.0,
                {DAY: [SunSample(600, 45.0, 100.0), SunSample(600, 45.0, 101.0)]},
                self.photos,
            )


if __name__ == "__main__":
    unittest.main()
