"""Streaming vs one-shot consistency and observation boundary tests."""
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
    SerialReceiver,
    decode_observation,
    stable_horizon,
)
from tests.helpers import build_frame

CFG = RxConfig(candidates=[Candidate(4)], reset_bound=20)


class StreamingTests(unittest.TestCase):
    def test_segmented_feed_matches_one_shot(self):
        from tests.helpers import build_frame
        frame_a = build_frame(0x17, Candidate(4))
        frame_b = build_frame(0x48, Candidate(4))
        observation = frame_a + [HIGH] + frame_b[1:]

        one_shot = decode_observation(observation, CFG)

        receiver = SerialReceiver(CFG)
        chunks = [observation[:5], observation[5:23], observation[23:50],
                  observation[50:]]
        published_along_the_way = []
        for chunk in chunks:
            receiver.feed(chunk)
            published_along_the_way.append(receiver.read().bytes)
        final = receiver.finish()

        self.assertEqual(final.bytes, one_shot.bytes)
        self.assertEqual(final.bytes, (0x17, 0x48))
        # Every prefix only published bytes the final result also contains,
        # in the same order -- no frame is ever retracted.
        for prefix in published_along_the_way:
            self.assertEqual(
                prefix, one_shot.bytes[: len(prefix)]
            )

    def test_feed_single_cells_matches_one_shot(self):
        observation = build_frame(0x3C, Candidate(4))
        receiver = SerialReceiver(CFG)
        for cell in observation:
            receiver.feed([cell])
        self.assertEqual(receiver.finish().bytes,
                         decode_observation(observation, CFG).bytes)

    def test_trailing_low_run_defers_publication(self):
        observation = build_frame(0x01, Candidate(4))
        # Cut inside the frame's LOW region (byte 0x01: only d0 is HIGH).
        # Cells beyond d0 are still LOW, so the buffered tail is a LOW run that
        # future data could still extend into a reset.
        cut = 20
        self.assertEqual(observation[cut - 1:cut], [LOW])
        receiver = SerialReceiver(CFG)
        receiver.feed(observation[:cut])
        self.assertEqual(receiver.read().frames, ())
        receiver.feed(observation[cut:])
        self.assertEqual(receiver.finish().bytes, (0x01,))

    def test_finish_twice_is_allowed_read_is_idempotent(self):
        receiver = SerialReceiver(CFG)
        receiver.feed(build_frame(0x00, Candidate(4)))
        first = receiver.finish()
        second = receiver.read()
        self.assertEqual(first.bytes, second.bytes)
        with self.assertRaises(RuntimeError):
            receiver.feed([HIGH])


class BoundaryTests(unittest.TestCase):
    def test_truncated_frame_is_not_reported(self):
        frame = build_frame(0x20, Candidate(4))
        result = decode_observation(frame[:-5], CFG)
        self.assertEqual(result.frames, ())
        self.assertTrue(any(d.reason == "truncated" for d in result.diagnostics))

    def test_stable_horizon_rules(self):
        self.assertEqual(stable_horizon([]), 0)
        self.assertEqual(stable_horizon([HIGH, HIGH]), 2)
        self.assertEqual(stable_horizon([HIGH, LOW, LOW]), 1)
        self.assertEqual(stable_horizon([LOW, LOW, LOW]), 0)
        self.assertEqual(stable_horizon([LOW, HIGH, LOW, LOW]), 2)

    def test_illegal_cell_state_rejected(self):
        with self.assertRaises(ValueError):
            decode_observation([HIGH, 2, LOW], CFG)
        receiver = SerialReceiver(CFG)
        with self.assertRaises(ValueError):
            receiver.feed([HIGH, 7])

    def test_exact_integer_sample_time_lands_on_that_cell(self):
        # With zero drift the centre of every even-indexed bit is an integer;
        # floor() must locate that exact cell rather than a neighbour.
        cfg = RxConfig(candidates=[Candidate(4)], reset_bound=100)
        frame = build_frame(0x00, Candidate(4))
        result = decode_observation(frame, cfg)
        ev = result.frames[0].candidates[0]
        for k in (0, 2, 4, 6, 8):
            centre = ev.samples[k * 3 + 1]
            self.assertEqual(centre.time.denominator, 1)
            self.assertEqual(centre.cell, centre.time.numerator)


if __name__ == "__main__":
    unittest.main()
