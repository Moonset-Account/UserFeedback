"""Tests for superimposition, registration offsets and the public threshold."""

import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from card_reviewer.io import sound_vcs_rule
from card_reviewer.model import RegistrationOffset
from card_reviewer.reconstruction import overlay_decode, verify_reconstruction


class TestOverlayGeometry(unittest.TestCase):
    """Hand-built cards so shift signs and windowing are checked exactly."""

    # N=2, width=2, m=2 -> one micro-row, raster width 4.
    card_a = (1, 0, 1, 0)   # blocks ["10", "10"]
    card_b = (1, 0, 0, 1)   # blocks ["10", "01"]

    def test_zero_offset_or_and_threshold(self):
        decoded, counts = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(0, 0), threshold=2,
        )
        # pixel0: OR(10,10)=10 -> count 1; pixel1: OR(10,01)=11 -> count 2
        self.assertEqual(counts, [1, 2])
        self.assertEqual(decoded, (0, 1))  # t=2: only the black pixel reads black

        self.assertEqual(
            overlay_decode(self.card_a, self.card_b, width=2, microcells=2,
                           offset=RegistrationOffset(0, 0), threshold=1)[0],
            (1, 1),
        )
        self.assertEqual(
            overlay_decode(self.card_a, self.card_b, width=2, microcells=2,
                           offset=RegistrationOffset(0, 0), threshold=3)[0],
            (0, 0),
        )

    def test_one_microcell_shift_mixes_adjacent_windows(self):
        decoded, counts = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(1, 0, "microcell"), threshold=2,
        )
        # Hand-computed with B source column c-1:
        # pixel0 window cols 0,1 sees B cols -1(missing=0),0 -> counts [2]
        # pixel1 window cols 2,3 sees B cols 1,2 -> OR counts 1.
        self.assertEqual(counts, [2, 1])
        self.assertEqual(decoded, (1, 0))

    def test_one_macro_block_shift(self):
        decoded, counts = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(2, 0, "microcell"), threshold=2,
        )
        # B shifted by a full block: pixel0 sees only out-of-range B;
        # pixel1 pairs A block1 with B block0 (both "10").
        self.assertEqual(counts, [1, 1])
        self.assertEqual(decoded, (0, 0))

    def test_pixel_unit_offset_maps_to_micro_shift(self):
        via_pixel_unit = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(1, 0, "pixel"), threshold=2,
        )
        via_micro = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(2, 0, "microcell"), threshold=2,
        )
        self.assertEqual(via_pixel_unit, via_micro)

    def test_vertical_shift_removes_b_from_single_row_raster(self):
        _, counts = overlay_decode(
            self.card_a, self.card_b,
            width=2, microcells=2,
            offset=RegistrationOffset(0, 1, "microcell"), threshold=1,
        )
        # height=1 micro-row: B source row -1 is outside -> B treated 0,
        # so counts equal A's per-block black counts: [1, 1].
        self.assertEqual(counts, [1, 1])

    def test_and_combination_rule(self):
        decoded, counts = overlay_decode(
            (1, 0), (0, 1),
            width=1, microcells=2,
            offset=RegistrationOffset(0, 0), threshold=1, transparency="and",
        )
        self.assertEqual(counts, [0])
        self.assertEqual(decoded, (0,))
        with self.assertRaises(ValueError):
            overlay_decode((1, 0), (0, 1), width=1, microcells=2,
                           offset=RegistrationOffset(0, 0), threshold=1,
                           transparency="xor")


class TestEndToEndReconstruction(unittest.TestCase):
    def test_sound_weighted_vcs_reads_all_patterns_at_zero_offset(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=4, width=2, weighted=True)
        patterns = [tuple((v >> k) & 1 for k in range(3, -1, -1)) for v in range(16)]
        report = verify_reconstruction(
            rule, patterns, [RegistrationOffset(0, 0)], threshold=2
        )
        self.assertTrue(report.ok)
        self.assertEqual(len(report.checks), 16)
        for check in report.checks:
            self.assertTrue(check.ok)
            self.assertEqual(check.outcomes_checked, 16)
            # White pixels always stack to exactly 1 black microcell and
            # black pixels to exactly 2, across every random outcome.
            if 0 in check.pattern:
                self.assertEqual(check.max_white_count, 1)
            if 1 in check.pattern:
                self.assertEqual(check.min_black_count, 2)
            if 0 in check.pattern and 1 in check.pattern:
                self.assertEqual(check.feasible_threshold_interval, (2, 2))

    def test_sound_rule_n6_all_64_patterns(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=6, width=3, weighted=True)
        patterns = [tuple((v >> k) & 1 for k in range(5, -1, -1)) for v in range(64)]
        report = verify_reconstruction(
            rule, patterns, [RegistrationOffset(0, 0)], threshold=2
        )
        self.assertTrue(report.ok)
        self.assertEqual(sum(c.outcomes_checked for c in report.checks), 64 * 64)

    def test_deterministic_shared_rule_zero_offset_passes(self):
        rule = sound_vcs_rule(mode="shared", n_pixels=2, width=2, weighted=False)
        report = verify_reconstruction(
            rule, [(0, 1)], [RegistrationOffset(0, 0)], threshold=2
        )
        self.assertTrue(report.ok)
        check = report.checks[0]
        self.assertEqual(check.outcomes_checked, 2)  # identity / swap permutation

    def test_misaligned_offset_is_detected_with_exact_witness(self):
        rule = sound_vcs_rule(mode="shared", n_pixels=2, width=2, weighted=False)
        report = verify_reconstruction(
            rule, [(0, 1)],
            [RegistrationOffset(1, 0, "pixel")],  # dx=1 macro pixel -> 2 microcells
            threshold=2,
        )
        self.assertFalse(report.ok)
        check = report.checks[0]
        self.assertFalse(check.ok)
        # Both permutation outcomes mis-decode pixel #1 (expected black, got white).
        self.assertEqual(check.failed_outcome_count, 2)
        self.assertEqual(len(check.failures), 2)
        for failure in check.failures:
            self.assertEqual(failure.pixel_index, 1)
            self.assertEqual(failure.expected, 1)
            self.assertEqual(failure.decoded, 0)
            self.assertEqual(failure.black_count, 1)
            self.assertEqual(failure.threshold, 2)
            self.assertEqual(failure.probability, F(1, 2))
            # Witness carries the full printed cards for reproduction.
            self.assertEqual(len(failure.card_a), 4)
            self.assertEqual(len(failure.card_b), 4)

    def test_offset_list_mixes_good_and_bad_offsets(self):
        rule = sound_vcs_rule(mode="shared", n_pixels=2, width=2, weighted=False)
        report = verify_reconstruction(
            rule, [(0, 1)],
            [RegistrationOffset(0, 0), RegistrationOffset(2, 0, "microcell")],
            threshold=2,
        )
        self.assertFalse(report.ok)
        self.assertEqual(len(report.checks), 2)
        by_offset = {str(c.offset): c for c in report.checks}
        self.assertTrue(by_offset["(0, 0) microcell"].ok)
        self.assertFalse(by_offset["(2, 0) microcell"].ok)

    def test_threshold_too_low_or_too_high_fails(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2, weighted=True)
        too_low = verify_reconstruction(
            rule, [(0, 0)], [RegistrationOffset(0, 0)], threshold=1
        )
        self.assertFalse(too_low.ok)
        failure = too_low.checks[0].failures[0]
        self.assertEqual((failure.expected, failure.decoded, failure.black_count),
                         (0, 1, 1))

        too_high = verify_reconstruction(
            rule, [(1, 1)], [RegistrationOffset(0, 0)], threshold=3
        )
        self.assertFalse(too_high.ok)
        failure = too_high.checks[0].failures[0]
        self.assertEqual((failure.expected, failure.decoded, failure.black_count),
                         (1, 0, 2))

    def test_empty_offsets_rejected(self):
        rule = sound_vcs_rule(mode="independent", n_pixels=2, width=2)
        with self.assertRaises(ValueError):
            verify_reconstruction(rule, [(0, 0)], [], threshold=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
