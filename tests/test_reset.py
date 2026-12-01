"""Line reset and post-reset re-lock tests."""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import unittest

from serial_rx.model import (
    HIGH,
    LOW,
    MISSING,
    Candidate,
    RxConfig,
    decode_observation,
)
from tests.helpers import build_frame

WIDTH = 4
CFG = RxConfig(candidates=[Candidate(WIDTH)], reset_bound=10)


class ResetTests(unittest.TestCase):
    def test_long_low_run_is_reported_as_reset(self):
        # 12 consecutive LOW cells > reset_bound 10.
        cells = [HIGH] + [LOW] * 12 + [HIGH] * 4
        result = decode_observation(cells, CFG)
        self.assertEqual(len(result.resets), 1)
        reset = result.resets[0]
        self.assertEqual((reset.start_cell, reset.end_cell), (1, 13))
        self.assertEqual(reset.length, 12)

    def test_low_run_equal_to_bound_is_not_reset(self):
        cells = [HIGH] + [LOW] * 10 + [HIGH] * 4
        result = decode_observation(cells, CFG)
        self.assertEqual(result.resets, ())

    def test_frame_crossing_reset_is_rejected(self):
        # A long unlocked LOW run followed by noise that cannot satisfy any
        # frame: the run itself is reported as a reset and no frame is locked.
        cells = [HIGH] + [LOW] * 13 + [HIGH, LOW, HIGH, MISSING] + [HIGH] * 4
        result = decode_observation(cells, CFG)
        self.assertEqual(len(result.resets), 1)
        self.assertEqual(result.frames, ())

    def test_relock_requires_full_idle_high_after_reset(self):
        # Reset run, then only two HIGH cells (half a bit width), then a frame.
        frame = build_frame(0x05, Candidate(WIDTH))
        cells = (
            [HIGH]
            + [LOW] * 12              # reset
            + [HIGH] * 2              # insufficient idle (< one bit width)
            + frame[1:]
        )
        result = decode_observation(cells, CFG)
        self.assertTrue(any(d.reason == "no_idle" for d in result.diagnostics))
        self.assertEqual(result.frames, ())

    def test_relock_succeeds_after_full_idle(self):
        frame = build_frame(0x05, Candidate(WIDTH))
        cells = (
            [HIGH]
            + [LOW] * 12                       # reset
            + [HIGH] * WIDTH                   # one full bit width idle
            + frame[1:]
        )
        result = decode_observation(cells, CFG)
        self.assertEqual(result.bytes, (0x05,))

    def test_missing_cell_breaks_idle_run(self):
        frame = build_frame(0x05, Candidate(WIDTH))
        idle = [HIGH] * WIDTH
        idle[1] = MISSING
        cells = [HIGH] + [LOW] * 12 + idle + frame[1:]
        result = decode_observation(cells, CFG)
        self.assertEqual(result.frames, ())
        self.assertTrue(any(d.reason == "no_idle" for d in result.diagnostics))

    def test_two_frames_separated_by_reset(self):
        first = build_frame(0x11, Candidate(WIDTH))
        second = build_frame(0x22, Candidate(WIDTH))
        cells = (
            first
            + [LOW] * 12                                   # reset
            + [HIGH] * (WIDTH + 1)                         # full idle + edge lead
            + second[1:]
        )
        result = decode_observation(cells, CFG)
        self.assertEqual(result.bytes, (0x11, 0x22))
        self.assertEqual(len(result.resets), 1)


if __name__ == "__main__":
    unittest.main()
