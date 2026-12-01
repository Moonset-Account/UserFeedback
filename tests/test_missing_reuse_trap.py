"""The missing-cell reuse trap highlighted in the problem statement.

A single missing observation cell reached from samples of two bits is one
level, not two. Filling it independently per bit can fabricate a frame with
legal start/stop and even parity that the shared-cell evidence cannot support.
"""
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
    naive_independent_fill_decode,
)

# width=2, offsets (-1/2, +1) make the right sample of bit k and the left
# sample of bit k+1 floor into the same cell:
#   bit 0 start: (1, 2, 3), bit 1 d0: (3, 4, 5), ..., bit 9 stop: (19,20,21)
OFFSETS = (Fraction(-1, 2), Fraction(1))
CAND = Candidate(2)
EDGE = 1


def base_trace():
    cells = [HIGH] * 22
    for i in range(1, 19):
        cells[i] = LOW
    for i in (19, 20, 21):  # stop bit
        cells[i] = HIGH
    return cells


class MissingReuseTrapTests(unittest.TestCase):
    def setUp(self):
        self.cfg = RxConfig(candidates=[CAND], offsets=OFFSETS, reset_bound=50)

    def test_concrete_layout_is_a_legal_zero_frame(self):
        result = decode_observation(base_trace(), self.cfg)
        self.assertEqual(result.bytes, (0x00,))

    def test_shared_missing_cell_with_contradictory_needs_is_rejected(self):
        trap = base_trace()
        # start (1,2,3): LOW, HIGH, m -> start bit equals m, legal needs m=LOW
        trap[2] = HIGH
        trap[3] = MISSING
        # d0 (3,4,5): m, LOW, HIGH -> d0 equals m
        trap[4] = LOW
        trap[5] = HIGH
        # parity (17,18,19) pinned HIGH concretely -> data must hold an odd
        # number of ones, forcing d0=1, i.e. the shared cell m must be HIGH.
        trap[17] = HIGH
        trap[18] = HIGH
        trap[19] = HIGH

        result = decode_observation(trap, self.cfg)
        self.assertEqual(result.frames, ())
        self.assertTrue(
            any(d.edge_cell == EDGE and d.reason == "constraint"
                for d in result.diagnostics)
        )

    def test_naive_independent_fill_fabricates_a_byte(self):
        trap = base_trace()
        trap[2] = HIGH
        trap[3] = MISSING
        trap[4] = LOW
        trap[5] = HIGH
        trap[17] = HIGH
        trap[18] = HIGH
        trap[19] = HIGH

        # The deliberately wrong decoder treats the two uses of cell 3 as
        # independent and assembles a "legal" byte the evidence cannot support.
        fabricated = naive_independent_fill_decode(
            trap, self.cfg, edge_cell=EDGE, candidate=CAND
        )
        self.assertEqual(fabricated, 0x01)

    def test_same_layout_with_concrete_shared_cell_is_supported(self):
        trace = base_trace()
        trace[2] = HIGH
        trace[3] = LOW       # shared cell given one real level
        trace[4] = LOW
        trace[5] = HIGH
        # parity stays LOW so the all-zero data satisfies even parity
        result = decode_observation(trace, self.cfg)
        self.assertEqual(result.bytes, (0x00,))

    def test_variables_are_identity_shared_across_bits(self):
        trace = base_trace()
        trace[3] = MISSING  # referenced once by start, once by d0
        result = decode_observation(trace, self.cfg)
        ev = result.frames[0].candidates[0]
        # Exactly one variable although two of the 30 samples hit cell 3.
        self.assertEqual(ev.variables, (-4,))
        touching = [s for s in ev.samples if s.cell == 3]
        self.assertEqual(len(touching), 2)
        self.assertTrue(all(s.level == MISSING for s in touching))


if __name__ == "__main__":
    unittest.main()
