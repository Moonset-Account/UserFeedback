"""Boundary scenarios required by the specification:

* pointer mutation to an unrelated pointer: three consecutive
  consistent frames are required before re-delineation, unconfirmed
  payload before them is reported as a gap;
* explicit frame loss exactly at a justification point;
* arbitrary input chunking across a mixed scenario.
"""
from __future__ import annotations

import unittest

from support import (
    FMT,
    LineEncoder,
    LineReceiver,
    assert_containers_match,
    gap_positions,
    group_containers,
    placed_stream,
    source_bytes,
)

CODE = {"none": 0, "positive": 1, "negative": 2}


def encode(actions, initial_pointer=0, src=None, jumps=()):
    """Build frames; ``jumps`` maps frame index -> new pointer."""
    need = sum(FMT.payload_count(CODE[a]) for a in actions)
    enc = LineEncoder(FMT, initial_pointer=initial_pointer)
    enc.push(src if src is not None else source_bytes(need + 8))
    frames, skipped = [], {}
    for i, action in enumerate(actions):
        for target in [j for j in jumps if j[0] == i]:
            skipped[i] = enc.jump(target[1])
        frames.append(enc.frame(action))
    return enc, frames, skipped


class TestPointerMutation(unittest.TestCase):
    def test_remap_requires_three_consistent_frames(self):
        actions = ["none", "none", "none", "none", "none", "none", "none"]
        enc, frames, skipped = encode(actions, jumps=[(2, 2)])
        self.assertEqual(len(skipped[2]), 2)  # slip (0 - 2) mod 4 = 2 bytes

        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed(frames[1])
        self.assertTrue(rx.aligned)
        self.assertEqual(len(rx.containers), 4)  # 16 placed bytes before
        before = list(rx.containers)

        # Frame 2 shows the unrelated pointer 2: confirmation starts.
        rx.feed(frames[2])
        self.assertFalse(rx.aligned)
        self.assertIsNone(rx.stable_pointer)
        self.assertEqual(rx.pending_confirmation, 1)
        self.assertEqual(list(rx.containers), before)  # nothing emitted yet

        # One more consistent frame is not enough.
        rx.feed(frames[3])
        self.assertFalse(rx.aligned)
        self.assertEqual(rx.pending_confirmation, 2)
        self.assertEqual(list(rx.containers), before)

        # Third consistent frame: re-delineate, buffered payload emitted.
        rx.feed(frames[4])
        self.assertTrue(rx.aligned)
        self.assertEqual(rx.stable_pointer, 2)
        self.assertEqual(rx.pending_confirmation, 0)
        self.assertGreater(len(rx.containers), 4)

        rx.feed(frames[5])
        rx.feed(frames[6])

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 2]
        after_placed = [p for p in placed if p[0][0] >= 2]
        expected = (
            group_containers(before_placed, 0, 4)
            + group_containers(after_placed, 2, 4)  # confirmed pointer = 2
        )
        assert_containers_match(self, rx.containers, expected)

        # The two leading bytes of frame 2 (before its first head) are a gap.
        self.assertEqual(len(rx.gaps), 1)
        self.assertEqual(rx.gaps[0].reason, "leading-unconfirmed-payload")
        self.assertEqual(gap_positions(rx.gaps[0]), ((2, 0), (2, 1)))

    def test_unconfirmed_partial_container_is_gapped(self):
        # Pointer 2 leaves a half-full container when the mutation hits.
        actions = ["none", "none", "none", "none"]
        enc, frames, _ = encode(actions, initial_pointer=2, jumps=[(1, 1)])

        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        # Frame 0: 8 placed bytes, heads at 2 and 6 -> 1 full container
        # plus 2 bytes of an incomplete one.
        self.assertEqual(len(rx.containers), 1)
        rx.feed(frames[1])  # unrelated pointer 1 -> mutation
        self.assertFalse(rx.aligned)
        rx.feed(frames[2])
        rx.feed(frames[3])
        self.assertTrue(rx.aligned)

        reasons = [g.reason for g in rx.gaps]
        self.assertEqual(
            reasons,
            [
                "leading-unconfirmed-payload",      # frame 0 slots 0..1
                "unconfirmed-payload-before-remap",  # interrupted partial
                "leading-unconfirmed-payload",      # frame 1 slot 0
            ],
        )
        self.assertEqual(gap_positions(rx.gaps[1]), ((0, 6), (0, 7)))

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 1]
        after_placed = [p for p in placed if p[0][0] >= 1]
        expected = (
            group_containers(before_placed, 2, 4)
            + group_containers(after_placed, 1, 4)
        )
        assert_containers_match(self, rx.containers, expected)

    def test_inconsistent_frame_restarts_confirmation(self):
        actions = ["none", "none", "none", "none", "none"]
        # Pointer 0 -> jump to 2 at frame 1 -> jump to 3 at frame 2.
        enc, frames, _ = encode(actions, jumps=[(1, 2), (2, 3)])

        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed(frames[1])  # candidate pointer 2, count 1
        self.assertEqual(rx.pending_confirmation, 1)
        rx.feed(frames[2])  # pointer 3 != 2: restart, frame 1 -> gap
        self.assertEqual(rx.pending_confirmation, 1)
        self.assertFalse(rx.aligned)
        rx.feed(frames[3])
        self.assertFalse(rx.aligned)
        rx.feed(frames[4])  # third consistent frame with pointer 3
        self.assertTrue(rx.aligned)
        self.assertEqual(rx.stable_pointer, 3)

        # The payload buffered under the failed candidate is a gap.
        remap_gaps = [g for g in rx.gaps
                      if g.reason == "unconfirmed-payload-before-remap"]
        self.assertEqual(len(remap_gaps), 1)
        self.assertEqual(
            gap_positions(remap_gaps[0]),
            tuple((1, s) for s in range(8)),  # frame 1, slots 0..7
        )

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 1]
        after_placed = [p for p in placed if p[0][0] >= 2]
        expected = (
            group_containers(before_placed, 0, 4)
            + group_containers(after_placed, 3, 4)
        )
        assert_containers_match(self, rx.containers, expected)


class TestFrameLoss(unittest.TestCase):
    def test_loss_exactly_at_positive_justification(self):
        actions = ["none", "none", "positive", "none", "none"]
        enc, frames, _ = encode(actions)
        # Frame 2 applies the positive justification; it is lost.
        rx = LineReceiver(FMT)
        rx.feed(frames[0] + frames[1])
        rx.feed_frame_loss(1)
        self.assertFalse(rx.aligned)
        rx.feed(frames[3] + frames[4])
        self.assertTrue(rx.aligned)
        # The lost frame carried the +1 shift: pointer is now 1.
        self.assertEqual(rx.stable_pointer, 1)

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 2]
        after_placed = [p for p in placed if p[0][0] > 2]
        expected = (
            group_containers(before_placed, 0, 4)
            + group_containers(after_placed, 1, 4)
        )
        assert_containers_match(self, rx.containers, expected)

        self.assertEqual([g.reason for g in rx.gaps],
                         ["frame-loss", "leading-unconfirmed-payload"])
        self.assertEqual(
            gap_positions(rx.gaps[0]),
            tuple((2, s) for s in range(FMT.slots_per_frame)),
        )
        self.assertEqual(gap_positions(rx.gaps[1]), ((3, 0),))

    def test_loss_exactly_at_negative_justification(self):
        actions = ["none", "negative", "none", "none"]
        enc, frames, _ = encode(actions)
        # Frame 1 applies the negative justification; it is lost.
        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed_frame_loss(1)
        rx.feed(frames[2] + frames[3])
        self.assertTrue(rx.aligned)
        # The lost frame carried the -1 shift: pointer wrapped to 3.
        self.assertEqual(rx.stable_pointer, 3)

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 1]
        after_placed = [p for p in placed if p[0][0] > 1]
        expected = (
            group_containers(before_placed, 0, 4)
            + group_containers(after_placed, 3, 4)
        )
        assert_containers_match(self, rx.containers, expected)
        self.assertEqual([g.reason for g in rx.gaps],
                         ["frame-loss", "leading-unconfirmed-payload"])
        self.assertEqual(gap_positions(rx.gaps[1]),
                         ((2, 0), (2, 1), (2, 2)))

    def test_loss_of_interrupted_partial_container(self):
        # Pointer 2: frame 0 ends with a half-full container; frame 1 lost.
        actions = ["none", "none", "none"]
        enc, frames, _ = encode(actions, initial_pointer=2)
        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed_frame_loss(1)
        rx.feed(frames[2])
        reasons = [g.reason for g in rx.gaps]
        self.assertEqual(
            reasons,
            [
                "leading-unconfirmed-payload",   # frame 0 slots 0..1
                "interrupted-by-frame-loss",     # half-full container
                "frame-loss",                    # frame 1 slots
                "leading-unconfirmed-payload",   # frame 2 before head
            ],
        )
        self.assertEqual(gap_positions(rx.gaps[1]), ((0, 6), (0, 7)))

    def test_multiple_frame_loss_spanning_justifications(self):
        actions = ["none", "positive", "positive", "none", "none"]
        enc, frames, _ = encode(actions)
        # Frames 1 and 2 (both positive) are lost: pointer moves by +2.
        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed_frame_loss(2)
        rx.feed(frames[3] + frames[4])
        self.assertTrue(rx.aligned)
        self.assertEqual(rx.stable_pointer, 2)

        placed = placed_stream(enc.log)
        before_placed = [p for p in placed if p[0][0] < 1]
        after_placed = [p for p in placed if p[0][0] > 2]
        expected = (
            group_containers(before_placed, 0, 4)
            + group_containers(after_placed, 2, 4)
        )
        assert_containers_match(self, rx.containers, expected)
        loss_gaps = [g for g in rx.gaps if g.reason == "frame-loss"]
        self.assertEqual(len(loss_gaps), 1)
        self.assertEqual(
            gap_positions(loss_gaps[0]),
            tuple((f, s) for f in (1, 2) for s in range(FMT.slots_per_frame)),
        )

    def test_unrelated_pointer_after_loss_needs_confirmation(self):
        actions = ["none", "none", "none", "none", "none"]
        enc, frames, _ = encode(actions, jumps=[(2, 2)])
        # Frame 1 lost; frame 2 shows an unrelated pointer (delta 2 > 1).
        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        rx.feed_frame_loss(1)
        rx.feed(frames[2])
        self.assertFalse(rx.aligned)
        self.assertEqual(rx.pending_confirmation, 1)
        rx.feed(frames[3])
        rx.feed(frames[4])
        self.assertTrue(rx.aligned)
        self.assertEqual(rx.stable_pointer, 2)


class TestMixedScenarioChunking(unittest.TestCase):
    def _run_mixed(self, chunk_sizes):
        actions = ["none", "positive", "negative", "none",
                   "positive",  # frame 4: dropped on the line
                   "none", "none", "none", "none", "none"]
        enc, frames, _ = encode(actions, jumps=[(7, 2)])
        rx = LineReceiver(FMT)
        parts = [b"".join(frames[0:4]), b"".join(frames[5:7]),
                 b"".join(frames[7:10])]
        i = 0
        for part_index, part in enumerate(parts):
            offset = 0
            while offset < len(part):
                n = chunk_sizes[i % len(chunk_sizes)]
                rx.feed(part[offset : offset + n])
                offset += n
                i += 1
            if part_index == 0:
                rx.feed_frame_loss(1)  # frame 4 lost at its justification
        return rx

    def test_mixed_scenario_arbitrary_chunking(self):
        ref = self._run_mixed([10 ** 6])  # effectively one-shot
        self.assertTrue(ref.aligned)
        self.assertEqual(ref.stable_pointer, 2)
        self.assertGreater(len(ref.containers), 0)
        self.assertGreater(len(ref.gaps), 0)
        for sizes in ([1], [2, 3, 5, 7, 11, 13], [FMT.frame_len - 1]):
            rx = self._run_mixed(sizes)
            self.assertEqual(rx.containers, ref.containers, msg=f"{sizes}")
            self.assertEqual(rx.gaps, ref.gaps, msg=f"{sizes}")
            self.assertEqual(rx.aligned, ref.aligned)
            self.assertEqual(rx.stable_pointer, ref.stable_pointer)


if __name__ == "__main__":
    unittest.main()
