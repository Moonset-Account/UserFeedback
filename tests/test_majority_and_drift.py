"""Majority decision, missing-cell handling and ambiguity range tests."""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import unittest
from fractions import Fraction

from serial_rx.model import (
    HIGH,
    LOW,
    MISSING,
    Candidate,
    RxConfig,
    decode_observation,
)
from tests.helpers import build_frame, default_config, sample_cells


class MajorityTests(unittest.TestCase):
    def test_two_concrete_agree_win_over_third(self):
        cells = build_frame(0x00, Candidate(4))
        cells_of = sample_cells(Candidate(4), 1,
                                (Fraction(-1, 2), Fraction(1, 2)), 1)
        # Flip one d0 sample HIGH; the other two LOW samples must win.
        cells[cells_of[0]] = HIGH
        result = decode_observation(cells, default_config())
        self.assertEqual(result.bytes, (0x00,))

    def test_split_vote_with_missing_is_ambiguous(self):
        offsets = (Fraction(-1), Fraction(1))  # three distinct cells per bit
        cells = build_frame(0x00, Candidate(4), offsets=offsets)
        # Two free data bits (d0, d1) each with a split vote; parity is pinned
        # concrete LOW, so even parity admits (d0,d1) in {(0,0),(1,1)} ->
        # bytes 0x00 and 0x03.
        for bit in (1, 2):
            c = sample_cells(Candidate(4), 1, offsets, bit)
            self.assertEqual(len(set(c)), 3)
            cells[c[0]] = HIGH
            cells[c[2]] = MISSING
        cfg = RxConfig(candidates=[Candidate(4)], reset_bound=100, offsets=offsets)
        result = decode_observation(cells, cfg)
        self.assertEqual(len(result.frames), 1)
        frame = result.frames[0]
        self.assertTrue(frame.ambiguous)
        self.assertEqual(set(frame.byte_values), {0x00, 0x03})
        self.assertIsNone(frame.byte)

    def test_single_split_bit_is_resolved_by_even_parity(self):
        offsets = (Fraction(-1), Fraction(1))
        cells = build_frame(0x00, Candidate(4), offsets=offsets)
        c = sample_cells(Candidate(4), 1, offsets, 1)  # d0 split vote
        cells[c[0]] = HIGH
        cells[c[2]] = MISSING
        cfg = RxConfig(candidates=[Candidate(4)], reset_bound=100, offsets=offsets)
        # Only the assignment d0=0 satisfies even parity with parity bit 0.
        result = decode_observation(cells, cfg)
        self.assertEqual(result.bytes, (0x00,))
        self.assertFalse(result.frames[0].ambiguous)

    def test_missing_cell_reused_twice_is_one_variable(self):
        # w=4 offsets +/-1/2: bit samples are (a, b, b) -- the second and third
        # samples floor into the same cell. Marking b missing yields one
        # variable used twice, not two independent fill-ins.
        cells = build_frame(0x00, Candidate(4))
        start_cells = sample_cells(
            Candidate(4), 1, (Fraction(-1, 2), Fraction(1, 2)), 0
        )
        self.assertEqual(start_cells[1], start_cells[2])
        cells[start_cells[1]] = MISSING
        result = decode_observation(cells, default_config())
        ev = result.frames[0].candidates[0]
        # One distinct missing cell even though two samples reference it.
        self.assertEqual(ev.variables, (-start_cells[1] - 1,))
        self.assertEqual(result.bytes, (0x00,))

    def test_ambiguous_range_rendering(self):
        offsets = (Fraction(-1), Fraction(1))
        cells = build_frame(0x00, Candidate(4), offsets=offsets)
        for bit in (1, 2):
            c = sample_cells(Candidate(4), 1, offsets, bit)
            cells[c[0]] = HIGH
            cells[c[2]] = MISSING
        cfg = RxConfig(candidates=[Candidate(4)], reset_bound=100, offsets=offsets)
        result = decode_observation(cells, cfg)
        self.assertIn("[0x00..0x03]", result.render())


class DriftTests(unittest.TestCase):
    def test_candidate_with_drift_decodes(self):
        drift = Fraction(1, 10)
        candidate = Candidate(4, drift)
        cells = build_frame(0x5A, candidate)
        cfg = RxConfig(candidates=[candidate])
        result = decode_observation(cells, cfg)
        self.assertEqual(result.bytes, (0x5A,))

    def test_drift_moves_later_sample_cells(self):
        plain = sample_cells(Candidate(4), 1,
                             (Fraction(-1, 2), Fraction(1, 2)), 9)
        drifted = sample_cells(Candidate(4, Fraction(1, 2)), 1,
                               (Fraction(-1, 2), Fraction(1, 2)), 9)
        self.assertNotEqual(plain, drifted)

    def test_wrong_candidate_rejected_right_one_accepted(self):
        candidate = Candidate(4, Fraction(1, 4))
        cells = build_frame(0x12, candidate)
        cfg = RxConfig(candidates=[Candidate(3), candidate, Candidate(5)])
        result = decode_observation(cells, cfg)
        self.assertEqual(result.bytes, (0x12,))
        chosen = result.frames[0].candidates[0].candidate
        self.assertEqual(chosen, candidate)


if __name__ == "__main__":
    unittest.main()
