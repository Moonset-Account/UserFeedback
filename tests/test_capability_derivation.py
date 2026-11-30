import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from capderive import (  # noqa: E402
    CHILD_NOT_COVERED,
    FORBIDDEN_OVERLAP,
    PARENT_OVERFLOW_HIGH,
    PARENT_OVERFLOW_LOW,
    Capability,
    DerivationFailure,
    derive_capability,
    derive_or_raise,
    nearest_congruent,
    reconstruct,
)


class NearestCongruentTests(unittest.TestCase):
    def test_period_multiple_nearest(self):
        # Exact multiple returns itself.
        self.assertEqual(nearest_congruent(16, 8), 16)
        # Nearest window boundary.
        self.assertEqual(nearest_congruent(13, 8), 16)
        self.assertEqual(nearest_congruent(11, 8), 8)

    def test_tie_picks_smaller_address(self):
        # 12 is exactly halfway between 8 and 16 -> smaller address.
        self.assertEqual(nearest_congruent(12, 8), 8)
        # 4 is halfway between 0 and 8.
        self.assertEqual(nearest_congruent(4, 8), 0)

    def test_congruent_to_truncated_residue(self):
        # Residue 3 modulo 8: nearest congruent points are ..., 3, 11, 19.
        self.assertEqual(nearest_congruent(10, 8, 3), 11)
        self.assertEqual(nearest_congruent(6, 8, 3), 3)
        # Halfway between 3 and 11 is 7 -> smaller address 3.
        self.assertEqual(nearest_congruent(7, 8, 3), 3)

    def test_negative_target_uses_modulo_residue(self):
        # -5 modulo 4 == 3; nearest congruent to 0 is -1 (residue 3).
        self.assertEqual(nearest_congruent(0, 4, -5), -1)

    def test_invalid_period(self):
        with self.assertRaises(ValueError):
            nearest_congruent(0, 0)
        with self.assertRaises(ValueError):
            nearest_congruent(0, -2)


class ReconstructTests(unittest.TestCase):
    def test_exact_truncated_endpoints_inside_one_window(self):
        # E=1, m=3 -> G=2, P=16. B=4 -> 8, T=0 -> end residue 0 which expands
        # forward to 16 for this cursor window.
        base, end = reconstruct(cursor=10, exponent=1, base_mantissa=4,
                                end_mantissa=0, m_bits=3)
        self.assertEqual((base, end), (8, 16))

    def test_cross_window_restores_nearest_congruent(self):
        # E=2, m=3 -> G=4, P=32. Truncated endpoints 8 and 24.
        # Cursor 30: nearest congruent of 8 (..., -24, 8, 40) is 40;
        # nearest congruent of 24 (..., 24, 56) is 24. End expands forward.
        base, end = reconstruct(cursor=30, exponent=2, base_mantissa=2,
                                end_mantissa=6, m_bits=3)
        self.assertEqual(base, 40)
        self.assertEqual(end, 56)  # 24 + 32
        self.assertGreater(end, base)

    def test_equidistant_cursor_picks_smaller_base(self):
        # Truncated residues 8 (base) and 12 (end), period 16. Cursor 0 is
        # halfway between -8 and 8, so the smaller base -8 wins; for the end
        # residue 12 the candidates -4 and 12 are equidistant too, hence -4.
        base, end = reconstruct(cursor=0, exponent=1, base_mantissa=4,
                                end_mantissa=6, m_bits=3)
        self.assertEqual(base, -8)  # tie -> smaller address
        self.assertEqual(end, -4)   # tie -> smaller, then stays above base
        self.assertGreater(end, base)

        # A cursor just inside the window keeps both residues in the window.
        base, end = reconstruct(cursor=1, exponent=1, base_mantissa=4,
                                end_mantissa=6, m_bits=3)
        self.assertEqual((base, end), (8, 12))

    def test_end_expands_by_period_until_above_base(self):
        # Same mantissa for both: end must advance whole periods.
        base, end = reconstruct(cursor=20, exponent=1, base_mantissa=2,
                                end_mantissa=2, m_bits=3)
        self.assertEqual(base, 20)  # residue 4, nearest to 20 -> 20
        self.assertEqual(end, 36)   # 20 + period 16

    def test_field_width_validation(self):
        with self.assertRaises(ValueError):
            reconstruct(0, 0, 8, 0, m_bits=3)  # mantissa >= 2**m
        with self.assertRaises(ValueError):
            reconstruct(0, -1, 0, 0, m_bits=3)
        with self.assertRaises(ValueError):
            reconstruct(0, 0, 0, 0, m_bits=0)
        with self.assertRaises(ValueError):
            reconstruct(-1, 0, 0, 0, m_bits=3)

    def test_explicit_period_must_be_multiple_of_granularity(self):
        with self.assertRaises(ValueError):
            reconstruct(0, 1, 0, 0, m_bits=3, period=10)  # 10 % 2 != 0
        with self.assertRaises(ValueError):
            reconstruct(0, 1, 0, 0, m_bits=3, period=8)   # < 8 mantissae * G

    def test_explicit_period_changes_alignment_window(self):
        # G=2, natural period 16; override to 32.
        base, end = reconstruct(cursor=20, exponent=1, base_mantissa=4,
                                end_mantissa=0, m_bits=3, period=32)
        # base residue 8: candidates ..., 8, 40; cursor 20 -> 8.
        # end residue 0: nearest to 20 is 32; already above base -> no expand.
        self.assertEqual(base, 8)
        self.assertEqual(end, 32)


class ExactFitTests(unittest.TestCase):
    def setUp(self):
        self.parent = Capability(0, 64, permissions=0b1111)
        self.child = (8, 16)
        self.cursors = (8, 16)

    def test_picks_smallest_exponent_on_tie(self):
        result = derive_capability(
            self.parent, self.child, self.cursors, forbidden=[],
            e_bits=2, m_bits=3,
        )
        self.assertTrue(result.success)
        winner = result.unwrap()
        self.assertEqual(winner.worst_extra_bytes, 0)
        self.assertEqual(winner.encoding.exponent, 1)  # E=1, B=4
        self.assertEqual(winner.encoding.base_mantissa, 4)
        # End residue 0: nearest congruent end expands forward to 16.
        self.assertEqual(winner.encoding.end_mantissa, 0)
        self.assertEqual(winner.capability.base, 8)
        self.assertEqual(winner.capability.end, 16)
        # At least the three coarser encodings of [8, 16) are also exact and
        # the winner must itself be an exact, smallest-encoded candidate.
        exact = [item for item in result.valid_candidates
                 if item.worst_extra_bytes == 0]
        self.assertGreaterEqual(len(exact), 3)
        self.assertEqual(winner.worst_extra_bytes, 0)
        self.assertEqual(winner.encoding.encoded_value,
                         exact[0].encoding.encoded_value)
        # The full list is ordered by (extra bytes, packed encoding value).
        ordering_keys = [
            (item.worst_extra_bytes, item.encoding.encoded_value)
            for item in result.valid_candidates
        ]
        self.assertEqual(ordering_keys, sorted(ordering_keys))
        self.assertEqual(
            [item.worst_extra_bytes for item in result.valid_candidates],
            sorted(item.worst_extra_bytes for item in result.valid_candidates),
        )

    def test_permissions_default_and_narrowing(self):
        result = derive_capability(
            self.parent, self.child, self.cursors, forbidden=[],
            e_bits=2, m_bits=3, child_permissions=0b0010,
        )
        self.assertEqual(result.unwrap().capability.permissions, 0b0010)

    def test_derive_or_raise_returns_capability(self):
        derived = derive_or_raise(
            self.parent, self.child, self.cursors, forbidden=[],
            e_bits=2, m_bits=3,
        )
        self.assertEqual((derived.capability.base, derived.capability.end), (8, 16))


class CrossWindowTests(unittest.TestCase):
    def test_cursor_spanning_windows_keeps_coverage(self):
        # Parent [0, 128), child [8, 24), every cursor 0..32.
        parent = Capability(0, 128, permissions=0b11)
        result = derive_capability(
            parent, (8, 24), (0, 32), forbidden=[], e_bits=2, m_bits=3,
        )
        self.assertTrue(result.success)
        winner = result.unwrap()
        # Independently verify every cursor with the recorded encoding.
        enc = winner.encoding
        for cursor in range(0, 33):
            base, end = reconstruct(
                cursor, enc.exponent, enc.base_mantissa, enc.end_mantissa,
                enc.m_bits, enc.period,
            )
            self.assertLessEqual(base, 8)
            self.assertGreaterEqual(end, 24)
            self.assertGreaterEqual(base, 0)
            self.assertLessEqual(end, 128)
        self.assertGreaterEqual(winner.worst_extra_bytes, 0)

    def test_tight_parent_has_no_solution_and_reports_segments(self):
        # The child fills the useful span of a narrow parent. With only one
        # exponent bit the granularity is at most 2, so as the cursor crosses
        # alignment windows every encoding shifts its base or end: it either
        # leaks outside the parent or drops part of the child.
        parent = Capability(0, 48, permissions=0b11)
        result = derive_capability(
            parent, (8, 24), (8, 40), forbidden=[], e_bits=1, m_bits=3,
        )
        self.assertFalse(result.success)
        self.assertIsNone(result.derived)
        self.assertIsInstance(result.failure, DerivationFailure)
        failure = result.failure
        self.assertTrue(str(failure))
        # Closest candidates must carry at least one failing cursor segment.
        self.assertGreaterEqual(len(failure.closest), 1)
        report = failure.closest[0]
        self.assertGreater(report.failing_cursor_count, 0)
        self.assertTrue(report.failure_runs)
        run = report.failure_runs[0]
        self.assertLessEqual(run.cursor_lo, run.cursor_hi)
        self.assertTrue(run.reasons)
        # Across all diagnostics the diagnostic reasons include the coverage
        # failure and at least one parent-boundary overflow.
        all_reasons = {
            reason
            for candidate in result.candidates
            for run in candidate.failure_runs
            for reason in run.reasons
        }
        self.assertIn(CHILD_NOT_COVERED, all_reasons)
        self.assertTrue(
            PARENT_OVERFLOW_LOW in all_reasons or PARENT_OVERFLOW_HIGH in all_reasons
        )

    def test_derive_or_raise_raises_with_diagnostic(self):
        parent = Capability(0, 48, permissions=0b11)
        with self.assertRaises(DerivationFailure) as ctx:
            derive_or_raise(
                parent, (8, 24), (8, 40), forbidden=[], e_bits=1, m_bits=3,
            )
        self.assertTrue(ctx.exception.closest)


class ForbiddenTests(unittest.TestCase):
    def test_forbidden_neighbor_blocks_tight_encoding(self):
        parent = Capability(0, 64, permissions=0b1)
        # Child [9, 15). Any granular encoding covering it must include either
        # address 8 or 16; forbidding both adjacent bytes plus the outer side
        # leaves no feasible encoding.
        result = derive_capability(
            parent, (9, 15), (9, 15),
            forbidden=[(0, 9), (15, 64)],
            e_bits=2, m_bits=3,
        )
        # Reconstruction granularity cannot isolate [9, 15): no solution.
        self.assertFalse(result.success)
        all_reasons = {
            reason
            for candidate in result.candidates
            for run in candidate.failure_runs
            for reason in run.reasons
        }
        self.assertIn(FORBIDDEN_OVERLAP, all_reasons)
        self.assertIn(CHILD_NOT_COVERED, all_reasons)

    def test_forbidden_on_both_sides_with_feasible_encoding(self):
        parent = Capability(0, 64, permissions=0b1)
        # E=1 exact encoding [8,16) avoids both neighbors and covers [8,16).
        result = derive_capability(
            parent, (8, 16), (8, 16),
            forbidden=[(0, 8), (16, 24)],
            e_bits=2, m_bits=3,
        )
        self.assertTrue(result.success)
        winner = result.unwrap()
        self.assertEqual(
            (winner.capability.base, winner.capability.end), (8, 16)
        )
        self.assertEqual(winner.worst_extra_bytes, 0)

    def test_runs_are_maximal_consecutive_segments(self):
        parent = Capability(0, 48, permissions=0b1)
        result = derive_capability(
            parent, (8, 24), (8, 40), forbidden=[], e_bits=1, m_bits=2,
        )
        self.assertFalse(result.success)
        for report in result.candidates:
            cursors = [
                cursor
                for run in report.failure_runs
                for cursor in range(run.cursor_lo, run.cursor_hi + 1)
            ]
            # Runs are disjoint, ordered and fully cover the failing cursors.
            self.assertEqual(cursors, sorted(set(cursors)))
            for earlier, later in zip(report.failure_runs,
                                      report.failure_runs[1:]):
                self.assertGreater(later.cursor_lo, earlier.cursor_hi + 1)


class PermissionTests(unittest.TestCase):
    def test_requesting_missing_right_is_input_error(self):
        parent = Capability(0, 64, permissions=0b0001)
        with self.assertRaises(ValueError):
            derive_capability(
                parent, (8, 16), (8, 16), forbidden=[],
                e_bits=2, m_bits=3, child_permissions=0b0010,
            )

    def test_no_new_bits_even_when_subset_mask_overlaps(self):
        parent = Capability(0, 64, permissions=0b1100)
        result = derive_capability(
            parent, (8, 16), (8, 16), forbidden=[],
            e_bits=2, m_bits=3, child_permissions=0b0100,
        )
        self.assertEqual(result.unwrap().capability.permissions, 0b0100)


class SelectionTests(unittest.TestCase):
    def test_minimum_extra_bytes_then_encoded_value(self):
        # e=1, m=4: E=0 gives G=1, P=16, so [8,16) is exact.
        parent = Capability(0, 128, permissions=0b1)
        result = derive_capability(
            parent, (8, 16), (8, 16), forbidden=[], e_bits=1, m_bits=4,
        )
        winner = result.unwrap()
        self.assertEqual(winner.encoding.exponent, 0)
        self.assertEqual(winner.worst_extra_bytes, 0)
        # A looser valid encoding, if any, must expose no fewer bytes.
        for item in result.valid_candidates[1:]:
            self.assertGreaterEqual(item.worst_extra_bytes, 0)

    def test_single_cursor_position(self):
        parent = Capability(0, 32, permissions=0b1)
        result = derive_capability(
            parent, (4, 12), (7, 7), forbidden=[], e_bits=2, m_bits=3,
        )
        self.assertTrue(result.success)
        winner = result.unwrap()
        base, end = reconstruct(
            7, winner.encoding.exponent, winner.encoding.base_mantissa,
            winner.encoding.end_mantissa, winner.encoding.m_bits,
            winner.encoding.period,
        )
        self.assertLessEqual(base, 4)
        self.assertGreaterEqual(end, 12)

    def test_explicit_period_via_mapping_and_callable(self):
        parent = Capability(0, 256, permissions=0b1)
        kwargs = dict(
            child_range=(8, 16), cursor_range=(0, 40), forbidden=[],
            e_bits=2, m_bits=3,
        )
        mapping_result = derive_capability(
            parent, period={0: 32, 1: 32, 2: 64, 3: 128}, **kwargs
        )
        callable_result = derive_capability(
            parent, period=lambda e: 1 << (e + 3 + 1), **kwargs
        )
        self.assertTrue(mapping_result.success)
        self.assertTrue(callable_result.success)
        # Both use doubled windows: the winning period must equal 2 * natural.
        enc = mapping_result.unwrap().encoding
        self.assertEqual(enc.period, 1 << (enc.exponent + 4))


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.parent = Capability(0, 64, permissions=0b1)

    def test_child_outside_parent(self):
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (60, 70), (0, 10), forbidden=[],
                e_bits=2, m_bits=3,
            )

    def test_empty_or_reversed_ranges(self):
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (16, 16), (0, 10), forbidden=[],
                e_bits=2, m_bits=3,
            )
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (16, 8), (0, 10), forbidden=[],
                e_bits=2, m_bits=3,
            )
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (20, 10), forbidden=[],
                e_bits=2, m_bits=3,
            )

    def test_cursor_outside_parent(self):
        # The inclusive cursor ending at parent.end is outside because the last
        # legal address of [0, 64) is 63.
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (8, 64), forbidden=[],
                e_bits=2, m_bits=3,
            )
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (64, 64), forbidden=[],
                e_bits=2, m_bits=3,
            )

    def test_forbidden_overlaps_child(self):
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (8, 16), forbidden=[(12, 20)],
                e_bits=2, m_bits=3,
            )

    def test_bad_field_widths(self):
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (8, 16), forbidden=[],
                e_bits=0, m_bits=3,
            )
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (8, 16), forbidden=[],
                e_bits=2, m_bits=0,
            )

    def test_bad_explicit_period(self):
        with self.assertRaises(ValueError):
            derive_capability(
                self.parent, (8, 16), (8, 16), forbidden=[],
                e_bits=2, m_bits=3, period=12,  # not a multiple at E=1 (G=2? yes)
            )
        # 12 is divisible by 1,2,4 but not by 8 -> fails once E=3 is reached.


class FuzzInvariantTests(unittest.TestCase):
    """Re-derive every candidate independently and check structural claims."""

    @staticmethod
    def _independent_rebuild(cursor, exponent, b_mant, t_mant, m_bits, period):
        granularity = 1 << exponent

        def nearest(residue):
            r = residue % period
            k = (cursor - r) // period
            low = r + k * period
            high = low + period
            return low if cursor - low <= high - cursor else high

        base = nearest(b_mant * granularity)
        end = nearest(t_mant * granularity)
        while end <= base:
            end += period
        return base, end

    def test_reports_match_independent_reconstruction(self):
        import random

        rng = random.Random(20261201)
        for _ in range(25):
            parent_end = rng.randint(32, 256)
            parent = Capability(0, parent_end, permissions=0b101)
            child_lo = rng.randint(0, parent_end // 2)
            # Keep one address after the child so the inclusive cursor range
            # can always be generated inside [0, parent_end).
            child_hi = rng.randint(child_lo + 1, parent_end - 1)
            cursor_lo = rng.randint(0, child_lo)
            cursor_hi = rng.randint(child_hi, parent_end - 1)
            forbidden = []
            if rng.random() < 0.5 and child_hi + 4 <= parent_end:
                forbidden = [(child_hi, child_hi + 4)]

            result = derive_capability(
                parent, (child_lo, child_hi), (cursor_lo, cursor_hi),
                forbidden=forbidden, e_bits=2, m_bits=3,
            )
            self.assertEqual(len(result.candidates), 4 * 8 * 8)

            for report in result.candidates:
                enc = report.encoding
                expected_failures = 0
                failing_cursor_set: set[int] = set()
                for cursor in range(cursor_lo, cursor_hi + 1):
                    base, end = self._independent_rebuild(
                        cursor, enc.exponent, enc.base_mantissa,
                        enc.end_mantissa, enc.m_bits, enc.period,
                    )
                    # Compare against the shared primitive too.
                    shared = reconstruct(
                        cursor, enc.exponent, enc.base_mantissa,
                        enc.end_mantissa, enc.m_bits, enc.period,
                    )
                    self.assertEqual((base, end), shared)
                    self.assertGreater(end, base)

                    bad = (
                        base > child_lo
                        or end < child_hi
                        or base < 0
                        or end > parent_end
                        or any(base < s_hi and s_lo < end
                               for s_lo, s_hi in forbidden)
                    )
                    if bad:
                        expected_failures += 1
                        failing_cursor_set.add(cursor)

                self.assertEqual(
                    report.failing_cursor_count, expected_failures
                )
                run_cursors = {
                    cursor
                    for run in report.failure_runs
                    for cursor in range(run.cursor_lo, run.cursor_hi + 1)
                }
                self.assertEqual(run_cursors, failing_cursor_set)
                self.assertEqual(report.valid, expected_failures == 0)
                self.assertGreaterEqual(report.worst_extra_bytes, 0)

            if result.success:
                winner = result.unwrap()
                self.assertEqual(winner, result.valid_candidates[0])
                valid_encodings = {
                    report.encoding
                    for report in result.candidates
                    if report.valid
                }
                self.assertEqual(
                    {item.encoding for item in result.valid_candidates},
                    valid_encodings,
                )
                for item in result.valid_candidates:
                    self.assertGreaterEqual(item.worst_extra_bytes, 0)
                # Selection ordering: extra bytes, then packed encoding value.
                ordered = sorted(
                    result.valid_candidates,
                    key=lambda item: (
                        item.worst_extra_bytes,
                        item.encoding.encoded_value,
                    ),
                )
                self.assertEqual(list(result.valid_candidates), ordered)
                self.assertEqual(
                    winner.capability.permissions, parent.permissions
                )


if __name__ == "__main__":
    unittest.main()
