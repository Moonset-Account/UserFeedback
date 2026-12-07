"""Offline functional tests for the show-through classifier.

All inputs are synthetic matrices generated in-process; there are no real
photographs, accounts, devices or network calls.  Every witness decomposition
is independently re-validated against the quantised photographs.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from showthrough import (  # noqa: E402
    MIRROR_H,
    MIRROR_V,
    AnalysisResult,
    analyze,
    brightness_matches,
    cell_options,
    flip_matrix,
    make_witness,
    mirror_index,
    pair_feasible,
    quantize_brightness,
    simulate_page,
    validate_decomposition,
)

W = 200.0
Q = 10.0
MAX_CODE = 190
LEVELS = [0, 40, 80]


class QuantizationTests(unittest.TestCase):
    def test_basic_bins_and_black_clip(self):
        self.assertEqual(quantize_brightness(0.0, Q, MAX_CODE), 0)
        self.assertEqual(quantize_brightness(9.99, Q, MAX_CODE), 0)
        self.assertEqual(quantize_brightness(10.0, Q, MAX_CODE), 10)
        self.assertEqual(quantize_brightness(164.0, Q, MAX_CODE), 160)
        # Negative true brightness is clipped to code 0.
        self.assertEqual(quantize_brightness(-5.0, Q, MAX_CODE), 0)

    def test_white_saturation_returns_max_code(self):
        self.assertEqual(quantize_brightness(190.0, Q, MAX_CODE), MAX_CODE)
        self.assertEqual(quantize_brightness(250.0, Q, MAX_CODE), MAX_CODE)

    def test_brightness_matches_ordinary_bin(self):
        self.assertTrue(brightness_matches(160.0, 160, Q, MAX_CODE, False))
        self.assertTrue(brightness_matches(169.999, 160, Q, MAX_CODE, False))
        self.assertFalse(brightness_matches(170.0, 160, Q, MAX_CODE, False))
        self.assertFalse(brightness_matches(159.999, 160, Q, MAX_CODE, False))

    def test_brightness_matches_saturated_is_lower_bound_only(self):
        # Only brightness >= max_code is required; no upper bound exists.
        self.assertTrue(brightness_matches(190.0, 190, Q, MAX_CODE, True))
        self.assertTrue(brightness_matches(400.0, 190, Q, MAX_CODE, True))
        self.assertFalse(brightness_matches(189.999, 190, Q, MAX_CODE, True))


class MirrorTests(unittest.TestCase):
    def test_mirror_index_directions(self):
        rows, cols = 2, 3
        self.assertEqual(mirror_index(0, 0, rows, cols, MIRROR_H), (0, 2))
        self.assertEqual(mirror_index(0, 2, rows, cols, MIRROR_H), (0, 0))
        self.assertEqual(mirror_index(0, 0, rows, cols, MIRROR_V), (1, 0))
        self.assertEqual(mirror_index(1, 2, rows, cols, MIRROR_V), (0, 2))
        self.assertEqual(mirror_index(1, 2, rows, cols, None), (1, 2))
        with self.assertRaises(ValueError):
            mirror_index(0, 0, rows, cols, "diagonal")

    def test_flip_matrix_roundtrip(self):
        matrix = [[1, 2, 3], [4, 5, 6]]
        self.assertEqual(flip_matrix(flip_matrix(matrix, MIRROR_H), MIRROR_H), matrix)
        self.assertEqual(flip_matrix(flip_matrix(matrix, MIRROR_V), MIRROR_V), matrix)
        self.assertEqual(flip_matrix(matrix, None), matrix)


class CellOptionTests(unittest.TestCase):
    def test_quantisation_slack_makes_two_assignments_feasible(self):
        # f=0,b=40 and f=40,b=0 both quantise to 160 on both photos for 0.9.
        front, back, _, _ = simulate_page([[0]], [[40]], 0.9, 0.9, W, Q, MAX_CODE)
        opts = cell_options(front[0][0], back[0][0], False, False,
                            LEVELS, 0.9, 0.9, W, Q, MAX_CODE)
        pairs = set(opts)
        self.assertIn((0, 40), pairs)
        self.assertIn((40, 0), pairs)

    def test_pair_feasible_detects_contradiction(self):
        # Ground truth generated with 0.5 cannot be explained by 0.3.
        front, back, fsat, bsat = simulate_page(
            [[80]], [[80]], 0.5, 0.5, W, Q, MAX_CODE
        )
        ok = pair_feasible(front, back, fsat, bsat, LEVELS,
                           0.3, 0.3, W, Q, MAX_CODE, None)
        self.assertIsNone(ok)
        ok = pair_feasible(front, back, fsat, bsat, LEVELS,
                           0.5, 0.5, W, Q, MAX_CODE, None)
        self.assertIsNotNone(ok)


class ClassificationTests(unittest.TestCase):
    def test_definite_front_stamp(self):
        front, back, _, _ = simulate_page([[40]], [[0]], 0.3, 0.3, W, Q, MAX_CODE)
        result = analyze(front, back, LEVELS, [(0.3, 0.3)], W, Q, MAX_CODE)
        self.assertTrue(result.feasible)
        self.assertTrue(result.definite_front[0][0])
        self.assertFalse(result.definite_blank[0][0])
        self.assertFalse(result.unknown[0][0])
        self.assertEqual(result.possible_front_levels[(0, 0)], [40])

    def test_definite_blank_when_only_back_ink_shows_through(self):
        # Front-aligned cell: no front ink, 40 units of back ink.
        front, back, _, _ = simulate_page([[0]], [[40]], 0.3, 0.3, W, Q, MAX_CODE)
        result = analyze(front, back, LEVELS, [(0.3, 0.3)], W, Q, MAX_CODE)
        self.assertTrue(result.feasible)
        self.assertTrue(result.definite_blank[0][0])
        # The cell is not literally empty: back ink is present in every option.
        fsat = [[v == MAX_CODE for v in row] for row in front]
        bsat = [[v == MAX_CODE for v in row] for row in back]
        detail = pair_feasible(front, back, fsat, bsat, LEVELS,
                               0.3, 0.3, W, Q, MAX_CODE, None)
        self.assertTrue(all(f == 0 and b > 0 for f, b in detail[(0, 0)]))
        self.assertIsInstance(result, AnalysisResult)

    def test_unknown_cell_gets_two_full_page_decompositions(self):
        front, back, _, _ = simulate_page([[0]], [[40]], 0.9, 0.9, W, Q, MAX_CODE)
        result = analyze(front, back, LEVELS, [(0.9, 0.9)], W, Q, MAX_CODE)
        self.assertTrue(result.unknown[0][0])
        self.assertEqual(result.witness_cell, (0, 0))
        zero = result.witness_without_front
        positive = result.witness_with_front
        self.assertEqual(zero["witness_front_ink"], 0)
        self.assertGreater(positive["witness_front_ink"], 0)
        self.assertEqual(zero["front_ink"][(0, 0)], 0)
        self.assertGreater(positive["front_ink"][(0, 0)], 0)
        # Both whole-page decompositions must independently reproduce the photos.
        self.assertEqual(
            validate_decomposition(zero, front, back, W, Q, MAX_CODE, None), []
        )
        self.assertEqual(
            validate_decomposition(positive, front, back, W, Q, MAX_CODE, None), []
        )

    def test_saturated_blank_paper_is_definite_blank_across_pairs(self):
        front, back, fsat, bsat = simulate_page(
            [[0]], [[0]], 0.5, 0.5, W, Q, MAX_CODE
        )
        self.assertEqual(front, [[MAX_CODE]])
        self.assertTrue(fsat[0][0] and bsat[0][0])
        result = analyze(front, back, LEVELS,
                         [(0.5, 0.5), (0.0, 0.0)], W, Q, MAX_CODE)
        self.assertTrue(result.feasible)
        self.assertTrue(result.definite_blank[0][0])

    def test_saturated_lower_bound_hides_light_ink(self):
        # Heavy paper white (W above max_code): small ink still saturates and
        # therefore cannot be ruled out from the saturated observation alone.
        w_big = 230.0
        front, back, _, _ = simulate_page(
            [[0]], [[0]], 0.5, 0.5, w_big, Q, MAX_CODE
        )
        self.assertEqual(front, [[MAX_CODE]])  # 230 -> saturated
        result = analyze(front, back, LEVELS, [(0.5, 0.5)], w_big, Q, MAX_CODE)
        # f=0 and f=40 both leave brightness >= 190, so the cell is unknown.
        self.assertTrue(result.unknown[0][0])
        self.assertEqual(set(result.possible_front_levels[(0, 0)]), {0, 40})
        for witness in (result.witness_with_front, result.witness_without_front):
            self.assertEqual(
                validate_decomposition(witness, front, back,
                                       w_big, Q, MAX_CODE, None), []
            )

    def test_mirror_registration_correct_direction_solves_page(self):
        front_ink = [[40, 0], [0, 80]]
        back_ink = [[0, 0], [0, 0]]
        front, back, fsat, bsat = simulate_page(
            front_ink, back_ink, 0.3, 0.3, W, Q, MAX_CODE, mirror=MIRROR_H
        )
        # Native back orientation is mirrored relative to the front: the front
        # stamp at (0,0) shows through to native back pixel (0,1), and the
        # stamp at (1,1) shows through to native back pixel (1,0).
        self.assertEqual(back[0], [190, 180])   # 200-0.3*40=188 -> 180
        self.assertEqual(back[1], [170, 190])   # 200-0.3*80=176 -> 170
        result = analyze(front, back, LEVELS, [(0.3, 0.3)], W, Q, MAX_CODE,
                         mirror=MIRROR_H)
        self.assertTrue(result.feasible)
        self.assertTrue(result.definite_front[0][0])
        self.assertTrue(result.definite_front[1][1])
        self.assertTrue(result.definite_blank[0][1])
        self.assertTrue(result.definite_blank[1][0])
        # The same data with the wrong mirror direction is contradictory.
        wrong = analyze(front, back, LEVELS, [(0.3, 0.3)], W, Q, MAX_CODE,
                        mirror=MIRROR_V)
        self.assertFalse(wrong.feasible)
        self.assertEqual(wrong.contradictions[0]["pair"], (0.3, 0.3))
        self.assertIn("cell", wrong.contradictions[0])

    def test_no_common_coefficient_reports_proof_contradictions(self):
        front, back, _, _ = simulate_page(
            [[80]], [[80]], 0.5, 0.5, W, Q, MAX_CODE
        )
        result = analyze(front, back, LEVELS,
                         [(0.3, 0.3), (0.2, 0.1)], W, Q, MAX_CODE)
        self.assertFalse(result.feasible)
        self.assertEqual(len(result.contradictions), 2)
        rejected_pairs = {c["pair"] for c in result.contradictions}
        self.assertEqual(rejected_pairs, {(0.3, 0.3), (0.2, 0.1)})
        for c in result.contradictions:
            self.assertEqual(c["cell"], (0, 0))
            self.assertIn("reason", c)

    def test_classification_uses_intersection_over_all_feasible_pairs(self):
        # Cell (0,0) ambiguous; cell (0,1) saturated blank on both photos.
        ambiguous_f, ambiguous_b, _, _ = simulate_page(
            [[0]], [[40]], 0.9, 0.9, W, Q, MAX_CODE
        )
        front = [ambiguous_f[0] + [MAX_CODE]]
        back = [ambiguous_b[0] + [MAX_CODE]]
        result = analyze(front, back, LEVELS,
                         [(0.9, 0.9), (0.8, 0.8)], W, Q, MAX_CODE)
        self.assertEqual(result.feasible_pairs, [(0.9, 0.9), (0.8, 0.8)])
        self.assertTrue(result.unknown[0][0])
        self.assertTrue(result.definite_blank[0][1])
        self.assertFalse(result.definite_front[0][0])

    def test_candidate_pair_rejected_by_one_cell_fails_whole_page(self):
        # Cell 0 is saturated blank (feasible under any pair); cell 1 is a
        # front stamp rendered with 0.3 and rejects the 0.9 candidate pair.
        blank_f, blank_b, _, _ = simulate_page(
            [[0]], [[0]], 0.9, 0.9, W, Q, MAX_CODE
        )
        strict_f, strict_b, _, _ = simulate_page(
            [[40]], [[0]], 0.3, 0.3, W, Q, MAX_CODE
        )
        front = [blank_f[0] + strict_f[0]]
        back = [blank_b[0] + strict_b[0]]
        result = analyze(front, back, LEVELS,
                         [(0.9, 0.9), (0.3, 0.3)], W, Q, MAX_CODE)
        self.assertEqual(result.feasible_pairs, [(0.3, 0.3)])
        rejected = {c["pair"] for c in result.contradictions}
        self.assertEqual(rejected, {(0.9, 0.9)})
        self.assertEqual(result.contradictions[0]["cell"], (0, 1))
        # Under the only surviving pair the strict cell is definitely front.
        self.assertTrue(result.definite_front[0][1])
        self.assertTrue(result.definite_blank[0][0])

    def test_masks_partition_the_page(self):
        front_ink = [[40, 0, 0], [0, 80, 0]]
        back_ink = [[0, 0, 40], [0, 0, 0]]
        front, back, _, _ = simulate_page(
            front_ink, back_ink, 0.3, 0.3, W, Q, MAX_CODE, mirror=MIRROR_H
        )
        result = analyze(front, back, LEVELS, [(0.3, 0.3)], W, Q, MAX_CODE,
                         mirror=MIRROR_H)
        self.assertTrue(result.feasible)
        for r in range(result.rows):
            for c in range(result.cols):
                memberships = sum((
                    result.definite_front[r][c],
                    result.definite_blank[r][c],
                    result.unknown[r][c],
                ))
                self.assertEqual(memberships, 1)

    def test_full_page_witness_covers_every_cell_and_roundtrips(self):
        # Whole sheet rendered with symmetric 0.9 coefficients.  Every non-blank
        # cell is ambiguous between front and back ink under both candidates.
        front_ink = [[40, 0, 0], [0, 80, 0]]
        back_ink = [[0, 40, 0], [80, 0, 0]]
        front, back, _, _ = simulate_page(
            front_ink, back_ink, 0.9, 0.9, W, Q, MAX_CODE, mirror=MIRROR_H
        )
        result = analyze(front, back, LEVELS,
                         [(0.9, 0.9), (1.0, 1.0)], W, Q, MAX_CODE,
                         mirror=MIRROR_H)
        self.assertTrue(result.feasible)
        self.assertEqual(result.feasible_pairs, [(0.9, 0.9), (1.0, 1.0)])
        # Blank cells stay blank; all inked cells are unknown under symmetric
        # show-through, so a witness cell always exists.
        self.assertIsNotNone(result.witness_cell)
        self.assertTrue(result.definite_blank[0][2])
        self.assertTrue(result.definite_blank[1][2])
        self.assertTrue(result.unknown[result.witness_cell[0]][result.witness_cell[1]])
        for witness in (result.witness_with_front, result.witness_without_front):
            self.assertEqual(len(witness["front_ink"]), result.rows * result.cols)
            self.assertEqual(len(witness["back_ink"]), result.rows * result.cols)
            self.assertEqual(
                validate_decomposition(witness, front, back,
                                       W, Q, MAX_CODE, MIRROR_H), []
            )
        # The two decompositions must disagree on front ink at the witness.
        cell = result.witness_cell
        self.assertEqual(result.witness_without_front["front_ink"][cell], 0)
        self.assertGreater(result.witness_with_front["front_ink"][cell], 0)

    def test_validator_detects_tampered_decomposition(self):
        front, back, _, _ = simulate_page([[0]], [[40]], 0.9, 0.9, W, Q, MAX_CODE)
        result = analyze(front, back, LEVELS, [(0.9, 0.9)], W, Q, MAX_CODE)
        witness = result.witness_with_front
        witness["front_ink"][(0, 0)] = 80  # no longer matches the photographs
        errors = validate_decomposition(witness, front, back, W, Q, MAX_CODE, None)
        self.assertTrue(errors)


class InputValidationTests(unittest.TestCase):
    def test_shape_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            analyze([[0, 0]], [[0]], [0], [(0.0, 0.0)], W, Q, MAX_CODE)

    def test_levels_must_contain_zero(self):
        front = back = [[0]]
        with self.assertRaises(ValueError):
            analyze(front, back, [40, 80], [(0.0, 0.0)], W, Q, MAX_CODE)

    def test_mask_accessor(self):
        front, back, _, _ = simulate_page([[0]], [[0]], 0.5, 0.5, W, Q, MAX_CODE)
        result = analyze(front, back, LEVELS, [(0.5, 0.5)], W, Q, MAX_CODE)
        self.assertIs(result.mask("definite_blank"), result.definite_blank)
        with self.assertRaises(KeyError):
            result.mask("nope")


if __name__ == "__main__":
    unittest.main(verbosity=2)
