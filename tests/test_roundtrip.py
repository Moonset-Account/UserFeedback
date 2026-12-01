"""Normal-path tests: round trips, parity, LSB order, back-to-back frames."""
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
from tests.helpers import build_frame, default_config


class RoundTripTests(unittest.TestCase):
    def test_all_zero_byte(self):
        cells = build_frame(0x00, Candidate(4))
        result = decode_observation(cells, default_config())
        self.assertEqual(result.bytes, (0x00,))
        self.assertEqual(len(result.frames), 1)
        self.assertFalse(result.frames[0].ambiguous)

    def test_all_one_byte_even_parity_high(self):
        cells = build_frame(0x7F, Candidate(4))
        result = decode_observation(cells, default_config())
        self.assertEqual(result.bytes, (0x7F,))
        frame = result.frames[0]
        # Seven data bits set -> odd number of ones -> parity bit must be 1.
        parity_samples = frame.candidates[0].samples[8 * 3:9 * 3]
        self.assertTrue(all(s.level == HIGH for s in parity_samples))

    def test_lsb_first_ordering(self):
        # 0x01 -> only d0 is HIGH; 0x40 -> only d6 is HIGH.
        for byte, high_bit in ((0x01, 1), (0x40, 7)):
            with self.subTest(byte=byte):
                cells = build_frame(byte, Candidate(4))
                result = decode_observation(cells, default_config())
                self.assertEqual(result.bytes, (byte,))
                ev = result.frames[0].candidates[0]
                for k in range(1, 8):
                    levels = {s.level for s in ev.samples[k * 3:k * 3 + 3]}
                    self.assertEqual(levels, {HIGH if k == high_bit else LOW})

    def test_several_bytes(self):
        payload = [0x00, 0x55, 0x2A, 0x7F, 0x41]
        frames = [build_frame(byte, Candidate(4)) for byte in payload]
        # One HIGH idle cell between frames guarantees the stop->start falling
        # edge that locks each successive frame.
        cells: list[int] = []
        for frame in frames:
            cells.extend(frame if not cells else [HIGH] + frame[1:])
        result = decode_observation(cells, default_config())
        self.assertEqual(result.bytes, tuple(payload))

    def test_recorded_sample_points(self):
        cells = build_frame(0x33, Candidate(4))
        result = decode_observation(cells, default_config())
        ev = result.frames[0].candidates[0]
        self.assertEqual(len(ev.samples), 30)
        # Times must be strictly grouped per bit and use exact rationals.
        for k in range(10):
            triple = ev.samples[k * 3:k * 3 + 3]
            self.assertTrue(all(isinstance(s.time, Fraction) for s in triple))
            self.assertLessEqual(triple[0].time, triple[1].time)
            self.assertLessEqual(triple[1].time, triple[2].time)
            # floor(time) must equal the located cell
            for s in triple:
                self.assertEqual(s.time.__floor__(), s.cell)


if __name__ == "__main__":
    unittest.main()
