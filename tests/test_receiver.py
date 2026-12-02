"""Core receiver mechanics: framing, justifications, positions, chunking."""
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
from line_adapter import FrameFormat


class TestFrameFormat(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(FMT.pjo_slot, 7)
        self.assertEqual(FMT.njo_slot, 8)
        self.assertEqual(FMT.slots_per_frame, 9)
        self.assertEqual(FMT.frame_len, 10)
        self.assertEqual(FMT.normal_payload, 8)
        self.assertEqual(FMT.normal_payload % FMT.container_len, 0)

    def test_normal_payload_must_be_multiple_of_container(self):
        with self.assertRaises(ValueError):
            FrameFormat(normal_slots=6, container_len=4)  # 7 % 4 != 0

    def test_container_len_bounds(self):
        with self.assertRaises(ValueError):
            FrameFormat(normal_slots=7, container_len=0)
        with self.assertRaises(ValueError):
            FrameFormat(normal_slots=7, container_len=65)  # 6-bit pointer

    def test_normal_slots_bound(self):
        with self.assertRaises(ValueError):
            FrameFormat(normal_slots=0, container_len=1)


class TestNormalStream(unittest.TestCase):
    def test_normal_frames_no_justification(self):
        src = source_bytes(16)  # 4 containers
        enc = LineEncoder(FMT, initial_pointer=0)
        enc.push(src)
        wire = enc.frame("none") + enc.frame("none")

        rx = LineReceiver(FMT)
        rx.feed(wire)

        self.assertTrue(rx.aligned)
        self.assertEqual(rx.stable_pointer, 0)
        self.assertEqual(rx.frames_seen, 2)
        self.assertEqual(rx.gaps, ())
        assert_containers_match(
            self, rx.containers, group_containers(placed_stream(enc.log), 0, 4)
        )
        # Spot-check positions: container 1 lives in frame 0 slots 4..7,
        # container 2 starts at frame 1 slot 0.
        self.assertEqual(
            tuple((p.frame, p.slot) for p in rx.containers[1].positions),
            ((0, 4), (0, 5), (0, 6), (0, 7)),
        )
        self.assertEqual(rx.containers[2].positions[0].frame, 1)
        self.assertEqual(rx.containers[2].positions[0].slot, 0)

    def test_cross_frame_container_heads(self):
        # Initial pointer 2: the first head sits at payload offset 2, so
        # containers straddle frame boundaries.
        src = source_bytes(16)
        enc = LineEncoder(FMT, initial_pointer=2)
        enc.push(src)
        wire = enc.frame("none") + enc.frame("none")

        rx = LineReceiver(FMT)
        rx.feed(wire)

        placed = placed_stream(enc.log)
        # Leading bytes before the first head are reported as a gap.
        self.assertEqual(len(rx.gaps), 1)
        self.assertEqual(rx.gaps[0].reason, "leading-unconfirmed-payload")
        self.assertEqual(gap_positions(rx.gaps[0]), ((0, 0), (0, 1)))
        # 16 placed bytes, first head at offset 2 -> 3 complete containers.
        assert_containers_match(self, rx.containers, group_containers(placed, 2, 4))
        # The second container spans frames 0 and 1.
        self.assertEqual(
            tuple((p.frame, p.slot) for p in rx.containers[1].positions),
            ((0, 6), (0, 7), (1, 0), (1, 1)),
        )


class TestJustifications(unittest.TestCase):
    def _run(self, actions, initial_pointer=0):
        need = sum(FMT.payload_count({"none": 0, "positive": 1, "negative": 2}[a])
                   for a in actions)
        src = source_bytes(need)
        enc = LineEncoder(FMT, initial_pointer=initial_pointer)
        enc.push(src)
        frames = [enc.frame(a) for a in actions]
        return src, enc, frames

    def test_positive_then_negative_adjacent(self):
        src, enc, frames = self._run(["positive", "negative", "none"])
        rx = LineReceiver(FMT)
        pointers = []
        for raw in frames:
            rx.feed(raw)
            pointers.append(rx.stable_pointer)
        # Pointer: 0 --(positive)--> 1 --(negative)--> 0.
        self.assertEqual(pointers, [0, 1, 0])
        self.assertEqual(rx.gaps, ())
        assert_containers_match(
            self, rx.containers, group_containers(placed_stream(enc.log), 0, 4)
        )
        # Positive frame skipped the PJO slot: frame 0 payload = slots 0..6.
        self.assertEqual(
            tuple((p.frame, p.slot) for p in rx.containers[1].positions),
            ((0, 4), (0, 5), (0, 6), (1, 0)),
        )
        # Negative frame also read the NJO slot: frame 1 payload = slots 0..8.
        self.assertIn((1, 8), tuple((p.frame, p.slot)
                                    for c in rx.containers for p in c.positions))

    def test_negative_then_positive_adjacent(self):
        src, enc, frames = self._run(["negative", "positive", "none"])
        rx = LineReceiver(FMT)
        pointers = []
        for raw in frames:
            rx.feed(raw)
            pointers.append(rx.stable_pointer)
        # Pointer: 0 --(negative)--> 3 --(positive)--> 0 (mod 4).
        self.assertEqual(pointers, [0, 3, 0])
        self.assertEqual(rx.gaps, ())
        assert_containers_match(
            self, rx.containers, group_containers(placed_stream(enc.log), 0, 4)
        )

    def test_pointer_wraparound(self):
        # Positive justification at pointer C-1 wraps to 0.
        src, enc, frames = self._run(["positive", "none"], initial_pointer=3)
        rx = LineReceiver(FMT)
        rx.feed(frames[0])
        self.assertEqual(rx.stable_pointer, 3)
        rx.feed(frames[1])
        self.assertEqual(rx.stable_pointer, 0)
        # 7 + 8 = 15 placed bytes, first head at offset 3 -> 3 containers.
        assert_containers_match(
            self, rx.containers, group_containers(placed_stream(enc.log), 3, 4)
        )
        self.assertEqual(gap_positions(rx.gaps[0]), ((0, 0), (0, 1), (0, 2)))

    def test_every_byte_position_matches_encoder_log(self):
        actions = ["none", "positive", "negative", "none", "positive", "none"]
        src, enc, frames = self._run(actions)
        rx = LineReceiver(FMT)
        rx.feed(b"".join(frames))
        assert_containers_match(
            self, rx.containers, group_containers(placed_stream(enc.log), 0, 4)
        )
        # No byte is lost, duplicated or reordered across the whole stream.
        emitted = [b for c in rx.containers for b in c.data]
        placed = [b for _, b in placed_stream(enc.log)]
        self.assertEqual(bytes(emitted), bytes(placed[: len(emitted)]))


class TestChunkedFeeding(unittest.TestCase):
    def test_arbitrary_chunking_is_transparent(self):
        actions = ["none", "positive", "negative", "none", "none"]
        need = sum(FMT.payload_count({"none": 0, "positive": 1, "negative": 2}[a])
                   for a in actions)
        enc = LineEncoder(FMT, initial_pointer=1)
        enc.push(source_bytes(need))
        wire = b"".join(enc.frame(a) for a in actions)

        ref = LineReceiver(FMT)
        ref.feed(wire)

        for sizes in ([1], [3, 1, 4, 1, 5, 9, 2, 6], [7, 13], [FMT.frame_len]):
            rx = LineReceiver(FMT)
            offset, i = 0, 0
            while offset < len(wire):
                n = sizes[i % len(sizes)]
                rx.feed(wire[offset : offset + n])
                offset += n
                i += 1
            self.assertEqual(rx.containers, ref.containers, msg=f"sizes={sizes}")
            self.assertEqual(rx.gaps, ref.gaps, msg=f"sizes={sizes}")
            self.assertEqual(rx.aligned, ref.aligned)
            self.assertEqual(rx.stable_pointer, ref.stable_pointer)


class TestCorruptHeaders(unittest.TestCase):
    def test_reserved_justification_code_rejected(self):
        rx = LineReceiver(FMT)
        bad = bytes([0xC0]) + bytes(FMT.slots_per_frame)  # code 3
        with self.assertRaises(ValueError):
            rx.feed(bad)

    def test_pointer_out_of_range_rejected(self):
        rx = LineReceiver(FMT)
        bad = bytes([0x05]) + bytes(FMT.slots_per_frame)  # pointer 5 >= C=4
        with self.assertRaises(ValueError):
            rx.feed(bad)


if __name__ == "__main__":
    unittest.main()
