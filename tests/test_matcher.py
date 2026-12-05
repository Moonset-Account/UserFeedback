"""Synthetic, fully offline tests for the plate_match matching library.

No real accounts, devices or external systems are involved; every input is
constructed in-process. The tests cover:

* ordinary single-solution matching with an un-punched labeled hole;
* all four fixture orientations;
* the explicit opposite-wear-direction exclusion and the (mathematically
  related) empty wear-intersection exclusion;
* boundary cases (point-like touching intervals, neutral/positive mixing);
* translation mismatch and injective (one-to-one) failures;
* same-orientation ambiguity with determined-vs-ambiguous aggregation;
* a unique-diameter anchor fixing assignments across all four orientations;
* multi-batch filtering and input validation;
* randomized round-trip property checks on synthetic plates.
"""

import random
import unittest

from plate_match import (
    DEFAULT_ORIENTATIONS,
    Interval,
    LabeledHole,
    ORIENTATION_0,
    ORIENTATION_180,
    ORIENTATION_90,
    ORIENTATION_270,
    RealHole,
    REASON_EMPTY_WEAR_INTERSECTION,
    REASON_NO_INJECTIVE_ASSIGNMENT,
    REASON_OPPOSITE_WEAR_DIRECTION,
    REASON_TRANSLATION_MISMATCH,
    ToolingBatch,
    WearDirection,
    check_wear_compatibility,
    evaluate_pairing,
    match_batch,
    match_batches,
    wear_direction_for,
    wear_interval_for,
)


def hole(label, x, y, d):
    return LabeledHole(label=label, x=x, y=y, diameter=d)


def real(real_id, x, y, d_low, d_high):
    return RealHole(
        real_id=real_id, x=x, y=y,
        diameter_low=d_low, diameter_high=d_high,
    )


class IntervalAndWearTests(unittest.TestCase):
    def test_interval_intersection_touching_and_empty(self):
        point = Interval.intersect([Interval(0, 1), Interval(1, 2)])
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point.low, 1.0)
        self.assertAlmostEqual(point.high, 1.0)

        self.assertIsNone(
            Interval.intersect([Interval(0, 1), Interval(2, 3)])
        )
        self.assertTrue(Interval(0, 1).contains(0.5))
        self.assertFalse(Interval(0, 1).contains(1.5))

    def test_invalid_interval_rejected(self):
        with self.assertRaises(ValueError):
            Interval(1, 0)

    def test_wear_direction_classification(self):
        self.assertEqual(
            wear_direction_for(Interval(0.1, 0.2)), WearDirection.POSITIVE
        )
        self.assertEqual(
            wear_direction_for(Interval(-0.2, -0.1)), WearDirection.NEGATIVE
        )
        self.assertEqual(
            wear_direction_for(Interval(-0.1, 0.1)), WearDirection.NEUTRAL
        )
        # Intervals that merely touch zero remain neutral (w == 0 feasible).
        self.assertEqual(
            wear_direction_for(Interval(0.0, 0.2)), WearDirection.NEUTRAL
        )
        self.assertEqual(
            wear_direction_for(Interval(-0.2, 0.0)), WearDirection.NEUTRAL
        )

    def test_wear_interval_for_pairing(self):
        label = hole("L1", 0, 0, 10)
        observed = real("R1", 0, 0, 10.4, 10.6)
        interval = wear_interval_for(label, observed)
        self.assertAlmostEqual(interval.low, 0.4)
        self.assertAlmostEqual(interval.high, 0.6)
        pairing = evaluate_pairing(label, observed)
        self.assertEqual(pairing.wear_direction, WearDirection.POSITIVE)

    def test_check_wear_compatibility_opposite_and_disjoint(self):
        label = hole("L1", 0, 0, 10)
        pos_pair = evaluate_pairing(label, real("R1", 0, 0, 10.5, 10.7))
        neg_pair = evaluate_pairing(label, real("R2", 0, 0, 9.2, 9.5))
        ok, interval, reason = check_wear_compatibility([pos_pair, neg_pair])
        self.assertFalse(ok)
        self.assertIsNone(interval)
        self.assertEqual(reason, REASON_OPPOSITE_WEAR_DIRECTION)

        weak_pos = evaluate_pairing(label, real("R3", 0, 0, 10.1, 10.2))
        strong_pos = evaluate_pairing(label, real("R4", 0, 0, 10.5, 10.7))
        ok, interval, reason = check_wear_compatibility(
            [weak_pos, strong_pos]
        )
        self.assertFalse(ok)
        self.assertIsNone(interval)
        self.assertEqual(reason, REASON_EMPTY_WEAR_INTERSECTION)


class OrientationTests(unittest.TestCase):
    def test_four_rotations(self):
        self.assertEqual(ORIENTATION_0.rotate(1, 2), (1, 2))
        self.assertEqual(ORIENTATION_90.rotate(1, 0), (0, 1))
        self.assertEqual(ORIENTATION_180.rotate(1, 2), (-1, -2))
        self.assertEqual(ORIENTATION_270.rotate(1, 0), (0, -1))
        self.assertEqual(len(DEFAULT_ORIENTATIONS), 4)


class BasicMatchingTests(unittest.TestCase):
    def test_single_solution_with_unpunched_label(self):
        # Distinct diameters on L1/L2 break the 180-degree label-swap
        # symmetry so the correspondence is unique across all orientations.
        batch = ToolingBatch(
            batch_id="B1",
            holes=(
                hole("L1", 0, 0, 10),
                hole("L2", 10, 0, 12),
                hole("L3", 0, 10, 15),  # not punched through on the plate
            ),
        )
        reals = [
            real("R1", 2, 3, 10.4, 10.6),
            real("R2", 12, 3, 12.4, 12.6),
        ]
        result = match_batch(batch, reals)
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.solutions), 1)
        solution = result.solutions[0]
        self.assertEqual(solution.orientation_name, "0deg")
        self.assertAlmostEqual(solution.tx, 2.0)
        self.assertAlmostEqual(solution.ty, 3.0)
        self.assertAlmostEqual(solution.wear_interval.low, 0.4)
        self.assertAlmostEqual(solution.wear_interval.high, 0.6)
        # Every real hole matched, labels used at most once, L3 unused.
        used_labels = {p.label for p in solution.pairings}
        self.assertEqual(len(used_labels), 2)
        self.assertNotIn("L3", used_labels)
        self.assertEqual(
            result.determined, {"R1": "L1", "R2": "L2"}
        )
        self.assertEqual(result.ambiguous, ())
        # Aggregated common-error envelopes.
        self.assertAlmostEqual(result.tx_range.low, 2.0)
        self.assertAlmostEqual(result.tx_range.high, 2.0)
        self.assertAlmostEqual(result.ty_range.low, 3.0)
        self.assertAlmostEqual(result.wear_range.low, 0.4)
        self.assertAlmostEqual(result.wear_range.high, 0.6)

    def test_all_four_orientations_feasible(self):
        batch = ToolingBatch(
            batch_id="B-ROT",
            holes=(hole("L1", 0, 0, 10), hole("L2", 5, 0, 12)),
        )
        tx, ty = 1.0, -1.0
        for orientation in DEFAULT_ORIENTATIONS:
            reals = []
            for index, labeled in enumerate(batch.holes):
                rx, ry = orientation.rotate(labeled.x, labeled.y)
                reals.append(
                    real(
                        f"R{index}",
                        rx + tx,
                        ry + ty,
                        labeled.diameter - 0.1,
                        labeled.diameter + 0.1,
                    )
                )
            result = match_batch(
                batch, reals, orientations=(orientation,)
            )
            self.assertTrue(
                result.feasible,
                msg=f"orientation {orientation.name} should be feasible",
            )
            self.assertEqual(len(result.solutions), 1)
            solution = result.solutions[0]
            self.assertEqual(solution.orientation_name, orientation.name)
            self.assertAlmostEqual(solution.tx, tx)
            self.assertAlmostEqual(solution.ty, ty)
            self.assertTrue(
                solution.wear_interval.contains(0.0)
            )


class WearConflictTests(unittest.TestCase):
    def _two_hole_batch(self):
        return ToolingBatch(
            batch_id="B-WEAR",
            holes=(hole("L1", 0, 0, 10), hole("L2", 10, 0, 10)),
        )

    def test_opposite_wear_directions_excluded(self):
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 10.5, 10.7),   # wear +0.5..+0.7
            real("R2", 10, 0, 9.2, 9.5),    # wear -0.8..-0.5
        ]
        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        reasons = {e.reason for e in result.exclusions}
        self.assertIn(REASON_OPPOSITE_WEAR_DIRECTION, reasons)
        flagged = [
            e for e in result.exclusions
            if e.reason == REASON_OPPOSITE_WEAR_DIRECTION
        ]
        self.assertTrue(
            all(set(e.real_ids) == {"R1", "R2"} for e in flagged)
        )

    def test_individually_valid_pairings_opposite_wear_combination_excluded(self):
        # Each real hole is a valid match for its label in isolation; only the
        # *combination* is illegal because the wear signs are opposite. The
        # rejected combination must surface as opposite_wear_direction rather
        # than a generic geometry failure.
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 10.5, 10.7),   # alone: fine, demands w > 0
            real("R2", 10, 0, 9.3, 9.5),    # alone: fine, demands w < 0
        ]
        # Isolated feasibility: each single hole matches the batch.
        self.assertTrue(match_batch(batch, [reals[0]]).feasible)
        self.assertTrue(match_batch(batch, [reals[1]]).feasible)

        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        reasons = {e.reason for e in result.exclusions}
        self.assertIn(REASON_OPPOSITE_WEAR_DIRECTION, reasons)
        for exclusion in result.exclusions:
            if exclusion.reason == REASON_OPPOSITE_WEAR_DIRECTION:
                self.assertEqual(
                    set(exclusion.real_ids), {"R1", "R2"}
                )

    def test_disjoint_positive_intervals_excluded(self):
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 10.1, 10.2),   # wear +0.1..+0.2
            real("R2", 10, 0, 10.5, 10.7),  # wear +0.5..+0.7 (same sign)
        ]
        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        reasons = {e.reason for e in result.exclusions}
        self.assertIn(REASON_EMPTY_WEAR_INTERSECTION, reasons)
        # Same sign must never be reported as an opposite-direction conflict.
        self.assertNotIn(REASON_OPPOSITE_WEAR_DIRECTION, reasons)

    def test_neutral_and_positive_compatible(self):
        # Neutral interval must overlap the positive-only one, otherwise the
        # empty-intersection rule (same sign family) correctly rejects it.
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 10.2, 10.6),    # wear +0.2..+0.6 (positive)
            real("R2", 10, 0, 10.4, 10.8),   # wear +0.4..+0.8 (positive)
        ]
        result = match_batch(batch, reals)
        self.assertTrue(result.feasible)
        interval = result.solutions[0].wear_interval
        self.assertAlmostEqual(interval.low, 0.4)
        self.assertAlmostEqual(interval.high, 0.6)

    def test_neutral_straddling_zero_and_positive(self):
        # A genuinely neutral interval (contains zero) intersected with a
        # positive-only interval yields a positive residual range.
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 9.9, 10.5),    # wear -0.1..+0.5 (neutral)
            real("R2", 10, 0, 10.4, 10.6),  # wear +0.4..+0.6 (positive)
        ]
        result = match_batch(batch, reals)
        self.assertTrue(result.feasible)
        interval = result.solutions[0].wear_interval
        self.assertAlmostEqual(interval.low, 0.4)
        self.assertAlmostEqual(interval.high, 0.5)
        self.assertNotIn(
            REASON_OPPOSITE_WEAR_DIRECTION,
            {e.reason for e in result.exclusions},
        )

    def test_boundary_touch_yields_point_interval(self):
        batch = self._two_hole_batch()
        reals = [
            real("R1", 0, 0, 10.0, 10.2),   # wear 0.0..0.2
            real("R2", 10, 0, 10.2, 10.4),  # wear 0.2..0.4 (touches)
        ]
        result = match_batch(batch, reals)
        self.assertTrue(result.feasible)
        interval = result.solutions[0].wear_interval
        self.assertAlmostEqual(interval.low, 0.2)
        self.assertAlmostEqual(interval.high, 0.2)


class GeometryAndInjectivityTests(unittest.TestCase):
    def test_translation_mismatch_excluded(self):
        batch = ToolingBatch(
            batch_id="B-GEO",
            holes=(hole("L1", 0, 0, 10), hole("L2", 10, 0, 10)),
        )
        reals = [
            real("R1", 1, 1, 10, 10),   # with L1 implies offset (1, 1)
            real("R2", 12, 0, 10, 10),  # with L2 implies offset (2, 0)
        ]
        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        reasons = {e.reason for e in result.exclusions}
        self.assertIn(REASON_TRANSLATION_MISMATCH, reasons)

    def test_two_reals_one_position_injective_failure(self):
        batch = ToolingBatch(
            batch_id="B-INJ",
            holes=(hole("L1", 0, 0, 10), hole("L2", 10, 0, 10)),
        )
        reals = [
            real("R1", 0, 0, 10, 10),
            real("R2", 0, 0, 10, 10),
        ]
        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        reasons = {e.reason for e in result.exclusions}
        self.assertIn(REASON_NO_INJECTIVE_ASSIGNMENT, reasons)

    def test_more_reals_than_labels_rejected(self):
        batch = ToolingBatch(batch_id="B-SMALL", holes=(hole("L1", 0, 0, 10),))
        reals = [
            real("R1", 0, 0, 10, 10),
            real("R2", 1, 0, 10, 10),
        ]
        result = match_batch(batch, reals)
        self.assertFalse(result.feasible)
        self.assertIn(
            REASON_NO_INJECTIVE_ASSIGNMENT,
            {e.reason for e in result.exclusions},
        )


class AmbiguityAggregationTests(unittest.TestCase):
    def test_same_orientation_two_correspondences_all_ambiguous(self):
        # Repeated equally-spaced pattern: the three real holes fit the four
        # labels under two different common translations.
        batch = ToolingBatch(
            batch_id="B-AMB",
            holes=tuple(
                hole(f"L{i + 1}", 5 * i, 0, 10) for i in range(4)
            ),
        )
        reals = [
            real("R1", 1, 0, 9.9, 10.1),
            real("R2", 6, 0, 9.9, 10.1),
            real("R3", 11, 0, 9.9, 10.1),
        ]
        result = match_batch(batch, reals, orientations=(ORIENTATION_0,))
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.solutions), 2)
        translations = sorted(
            (round(s.tx, 9), round(s.ty, 9)) for s in result.solutions
        )
        self.assertEqual(translations, [(-4.0, 0.0), (1.0, 0.0)])
        self.assertEqual(result.determined, {})
        self.assertEqual(sorted(result.ambiguous), ["R1", "R2", "R3"])
        # Envelope over the two solutions.
        self.assertAlmostEqual(result.tx_range.low, -4.0)
        self.assertAlmostEqual(result.tx_range.high, 1.0)
        self.assertAlmostEqual(result.ty_range.low, 0.0)
        # Assignment sets per real hole.
        r1_labels = {
            p.label for s in result.solutions for p in s.pairings
            if p.real_id == "R1"
        }
        self.assertEqual(r1_labels, {"L1", "L2"})
        r3_labels = {
            p.label for s in result.solutions for p in s.pairings
            if p.real_id == "R3"
        }
        self.assertEqual(r3_labels, {"L3", "L4"})

    def test_unique_diameter_anchor_fixes_every_assignment(self):
        batch = ToolingBatch(
            batch_id="B-ANCHOR",
            holes=(
                hole("L1", 0, 0, 10),
                hole("L2", 5, 0, 10),
                hole("L3", 5, 5, 8),
            ),
        )
        reals = [
            real("R1", 1, 0, 9.9, 10.1),
            real("R2", 6, 0, 9.9, 10.1),
            real("R3", 6, 5, 7.9, 8.1),
        ]
        result = match_batch(batch, reals, orientations=(ORIENTATION_0,))
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.solutions), 1)
        self.assertEqual(
            result.determined, {"R1": "L1", "R2": "L2", "R3": "L3"}
        )
        self.assertEqual(result.ambiguous, ())

    def test_cross_orientation_anchor_determined(self):
        # 180/90/270-degree symmetric d10 cluster plus a unique d6 anchor at
        # the rotation center (5, 5). All four orientations yield a solution;
        # only the anchor real hole keeps the same label in every one.
        batch = ToolingBatch(
            batch_id="B-SYM",
            holes=(
                hole("L1", 0, 0, 10),
                hole("L2", 10, 10, 10),
                hole("L3", 0, 10, 10),
                hole("L4", 10, 0, 10),
                hole("L5", 5, 5, 6),
            ),
        )
        reals = [
            real("Ra", 1, 1, 9.9, 10.1),
            real("Rb", 11, 11, 9.9, 10.1),
            real("Rc", 1, 11, 9.9, 10.1),
            real("Rd", 11, 1, 9.9, 10.1),
            real("Re", 6, 6, 5.9, 6.1),
        ]
        result = match_batch(batch, reals)
        self.assertTrue(result.feasible)
        self.assertEqual(len(result.solutions), 4)
        self.assertEqual(
            sorted(s.orientation_name for s in result.solutions),
            ["0deg", "180deg", "270deg", "90deg"],
        )
        self.assertEqual(result.determined, {"Re": "L5"})
        self.assertEqual(
            sorted(result.ambiguous), ["Ra", "Rb", "Rc", "Rd"]
        )
        # Each ambiguous real hole admits at least two labels overall.
        for real_id in result.ambiguous:
            labels = {
                p.label for s in result.solutions for p in s.pairings
                if p.real_id == real_id
            }
            self.assertGreaterEqual(len(labels), 2)


class MultiBatchAndValidationTests(unittest.TestCase):
    def test_match_batches_filters_infeasible_by_default(self):
        good = ToolingBatch(
            batch_id="GOOD",
            holes=(hole("L1", 0, 0, 10), hole("L2", 10, 0, 10)),
        )
        # Different label spacing makes the rigid two-point pattern unfit
        # under any translation (free translation alone cannot rescale it).
        bad = ToolingBatch(
            batch_id="BAD",
            holes=(hole("L1", 100, 100, 10), hole("L2", 113, 100, 10)),
        )
        reals = [
            real("R1", 1, 1, 9.9, 10.1),
            real("R2", 11, 1, 9.9, 10.1),
        ]
        filtered = match_batches([good, bad], reals)
        self.assertEqual([r.batch_id for r in filtered], ["GOOD"])

        full = match_batches([good, bad], reals, include_infeasible=True)
        self.assertEqual(
            [r.batch_id for r in full], ["GOOD", "BAD"]
        )
        self.assertFalse(full[1].feasible)
        self.assertTrue(full[1].exclusions)

    def test_input_validation(self):
        with self.assertRaises(ValueError):
            ToolingBatch(
                batch_id="DUP",
                holes=(hole("L1", 0, 0, 10), hole("L1", 1, 1, 10)),
            )
        with self.assertRaises(ValueError):
            real("R1", 0, 0, 10, 9)
        with self.assertRaises(ValueError):
            real("R1", 0, 0, 0, 1)
        with self.assertRaises(ValueError):
            hole("L1", 0, 0, 0)
        batch = ToolingBatch(batch_id="B", holes=(hole("L1", 0, 0, 10),))
        with self.assertRaises(ValueError):
            match_batches([], [real("R1", 0, 0, 10, 10)])
        with self.assertRaises(ValueError):
            match_batch(batch, [])
        with self.assertRaises(ValueError):
            match_batches(
                [batch, ToolingBatch(batch_id="B", holes=batch.holes)],
                [real("R1", 0, 0, 10, 10)],
            )
        with self.assertRaises(ValueError):
            match_batch(
                batch,
                [
                    real("R1", 0, 0, 10, 10),
                    real("R1", 1, 0, 10, 10),
                ],
            )


class RandomRoundTripTests(unittest.TestCase):
    def _validate_solution(self, batch, reals, solution, tol=1e-9):
        labels_by_id = {h.label: h for h in batch.holes}
        reals_by_id = {r.real_id: r for r in reals}
        # All real holes present exactly once; labels distinct.
        self.assertEqual(
            sorted(p.real_id for p in solution.pairings),
            sorted(r.real_id for r in reals),
        )
        used = [p.label for p in solution.pairings]
        self.assertEqual(len(used), len(set(used)))

        orientation = next(
            o for o in DEFAULT_ORIENTATIONS
            if o.name == solution.orientation_name
        )
        for pairing in solution.pairings:
            labeled = labels_by_id[pairing.label]
            observed = reals_by_id[pairing.real_id]
            rx, ry = orientation.rotate(labeled.x, labeled.y)
            self.assertAlmostEqual(observed.x - rx, solution.tx, delta=tol)
            self.assertAlmostEqual(observed.y - ry, solution.ty, delta=tol)
            expected = wear_interval_for(labeled, observed)
            self.assertAlmostEqual(
                pairing.wear_interval.low, expected.low
            )
            self.assertAlmostEqual(
                pairing.wear_interval.high, expected.high
            )
        ok, intersection, reason = check_wear_compatibility(
            solution.pairings
        )
        self.assertTrue(ok, msg=f"unexpected reason {reason}")
        self.assertEqual(intersection.low, solution.wear_interval.low)
        self.assertEqual(intersection.high, solution.wear_interval.high)

    def test_synthetic_round_trips(self):
        rng = random.Random(20261206)
        wear_choices = (0.31, -0.27, 0.0, 0.12, -0.4)
        for seed in range(8):
            rng.seed(1000 + seed)
            positions = set()
            labels = []
            while len(labels) < 6:
                pos = (
                    rng.randint(-20, 20),
                    rng.randint(-20, 20),
                )
                if pos in positions:
                    continue
                positions.add(pos)
                labels.append(
                    hole(
                        f"L{len(labels) + 1}",
                        pos[0],
                        pos[1],
                        rng.choice([8.0, 10.0, 12.0]),
                    )
                )
            batch = ToolingBatch(batch_id=f"RAND-{seed}", holes=tuple(labels))
            orientation = rng.choice(DEFAULT_ORIENTATIONS)
            tx = rng.randint(-5, 5)
            ty = rng.randint(-5, 5)
            wear = wear_choices[seed % len(wear_choices)]
            punched = rng.sample(labels, 4)

            reals = []
            expected_map = {}
            for index, labeled in enumerate(punched):
                rx, ry = orientation.rotate(labeled.x, labeled.y)
                center = labeled.diameter + wear
                reals.append(
                    real(
                        f"R{index + 1}",
                        rx + tx,
                        ry + ty,
                        center - 0.05,
                        center + 0.05,
                    )
                )
                expected_map[f"R{index + 1}"] = labeled.label

            result = match_batch(batch, reals)
            self.assertTrue(
                result.feasible,
                msg=f"seed {seed}: constructed plate must match",
            )
            for solution in result.solutions:
                self._validate_solution(batch, reals, solution)

            # The constructed correspondence must be among the solutions.
            found = False
            for solution in result.solutions:
                mapping = {p.real_id: p.label for p in solution.pairings}
                if (
                    mapping == expected_map
                    and solution.orientation_name == orientation.name
                    and abs(solution.tx - tx) < 1e-9
                    and abs(solution.ty - ty) < 1e-9
                    and solution.wear_interval.contains(wear)
                ):
                    found = True
                    break
            self.assertTrue(
                found,
                msg=f"seed {seed}: ground-truth correspondence not enumerated",
            )

            # And the batch must survive the multi-batch entry point.
            self.assertEqual(
                [r.batch_id for r in match_batches([batch], reals)],
                [batch.batch_id],
            )


if __name__ == "__main__":
    unittest.main()
