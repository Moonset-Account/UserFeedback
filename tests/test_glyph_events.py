"""Tests for glyph_events, checked against the public reference P23.py."""

from __future__ import annotations

import importlib.util
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import glyph_events as ge  # noqa: E402


def load_reference():
    spec = importlib.util.spec_from_file_location("P23", os.path.join(ROOT, "P23.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P23 = load_reference()


def reference(seed: int, n: int):
    p = P23.text_clusters(random.Random(seed), n)
    return bytes(p.data), p.events


class ReferenceEquivalence(unittest.TestCase):
    def test_matches_reference_generator(self):
        for seed in (0, 1, 2, 17, 42, 99, 123, 2026):
            for n in range(1, 7):
                wire, expected = reference(seed, n)
                with self.subTest(seed=seed, n=n):
                    self.assertEqual(ge.decode_wire(wire), expected)

    def test_own_generator_matches_reference(self):
        for seed in (0, 5, 17, 1234):
            for n in (1, 2, 5):
                with self.subTest(seed=seed, n=n):
                    self.assertEqual(
                        ge.build_records(random.Random(seed), n),
                        reference(seed, n),
                    )

    def test_reference_seed17_exact(self):
        wire, expected = reference(17, 4)
        self.assertEqual(ge.decode_wire(wire), expected)
        # The example record from the task statement.
        first = expected[:8]
        self.assertEqual(first[0], [5, ["cluster", "x"]])
        self.assertEqual(first[1], [13, ["cluster", "\U0001F469‍\U0001F3EB"]])
        self.assertEqual(first[-1], [32, ["end"]])


class ChunkingInvariance(unittest.TestCase):
    """Any split at all -- including inside UTF-8, marks and ZWJ -- is safe."""

    def wires(self):
        for seed in (0, 1, 17, 42):
            yield reference(seed, 3)[0]

    def test_every_byte_split(self):
        for wire in self.wires():
            expected = ge.decode_wire(wire)
            for cut in range(len(wire) + 1):
                with self.subTest(wire=wire[:8], cut=cut):
                    self.assertEqual(self._split(wire, [cut]), expected)

    def test_two_byte_splits(self):
        for wire in self.wires():
            expected = ge.decode_wire(wire)
            n = len(wire)
            for a in range(n + 1):
                for b in (a, a + 1, n // 2, n - 1):
                    if b < a:
                        continue
                    with self.subTest(cut=(a, b)):
                        self.assertEqual(self._split(wire, [a, b]), expected)

    def test_fixed_chunk_sizes(self):
        wire = reference(3, 4)[0]
        expected = ge.decode_wire(wire)
        for size in range(1, 12):
            with self.subTest(size=size):
                self.assertEqual(ge.decode_wire(wire, chunk_size=size), expected)

    def test_single_byte_feeding(self):
        wire = reference(17, 2)[0]
        stream = ge.GlyphStream(keep_events=True)
        for i in range(len(wire)):
            stream.feed(wire[i:i + 1])
        stream.finish()
        self.assertEqual(stream.events, ge.decode_wire(wire))

    def test_str_chunks(self):
        wire = reference(5, 2)[0]
        text = wire.decode("utf-8")
        expected = ge.decode_wire(wire)
        self.assertEqual(ge.decode_wire(text), expected)
        stream = ge.GlyphStream(keep_events=True)
        for ch in text:
            stream.feed(ch)
        stream.finish()
        self.assertEqual(stream.events, expected)

    @staticmethod
    def _split(wire: bytes, cuts):
        stream = ge.GlyphStream(keep_events=True)
        bounds = sorted({0, *[c for c in cuts if 0 <= c <= len(wire)], len(wire)})
        for a, b in zip(bounds, bounds[1:]):
            stream.feed(wire[a:b])
        stream.finish()
        return stream.events


class EventTiming(unittest.TestCase):
    """Events appear exactly when the bytes they depend on are complete."""

    def test_previous_cluster_visible_when_next_base_complete(self):
        stream = ge.GlyphStream()
        self.assertEqual(stream.feed("a".encode()), [])
        self.assertEqual(stream.feed("́".encode()), [])       # a+mark still open
        # First byte of the next base: nothing may appear yet.
        nxt = "字".encode()
        self.assertEqual(stream.feed(nxt[:1]), [])
        self.assertEqual(stream.feed(nxt[1:2]), [])
        self.assertEqual(stream.feed(nxt[2:]),
                         [[6, ["cluster", "á"]]])

    def test_mark_after_new_base_needs_no_event(self):
        stream = ge.GlyphStream()
        stream.feed("a".encode())
        self.assertEqual(stream.feed("b".encode()), [[2, ["cluster", "a"]]])
        self.assertEqual(stream.feed("́".encode()), [])
        self.assertEqual(stream.current_cluster, "b́")

    def test_zwj_next_base_joins_without_event(self):
        stream = ge.GlyphStream()
        stream.feed("👩".encode())
        self.assertEqual(stream.feed("‍".encode()), [])
        self.assertEqual(stream.feed("🏫".encode()), [])
        self.assertEqual(stream.current_cluster, "👩‍🏫")
        self.assertEqual(stream.feed("x".encode()),
                         [[12, ["cluster", "👩‍🏫"]]])

    def test_bar_terminates(self):
        stream = ge.GlyphStream()
        stream.feed("á".encode())
        self.assertEqual(stream.feed(b"|"),
                         [[4, ["cluster", "á"]], [4, ["end"]]])
        self.assertEqual(stream.feed(b"b"), [])

    def test_unfinished_cluster_not_emitted(self):
        stream = ge.GlyphStream(keep_events=True)
        stream.feed("abc".encode())
        stream.finish()
        self.assertEqual(stream.events, [[2, ["cluster", "a"]],
                                         [3, ["cluster", "b"]]])

    def test_truncated_utf8_rejected(self):
        stream = ge.GlyphStream()
        stream.feed("字".encode()[:2])
        self.assertEqual(stream.pending_bytes, 2)
        with self.assertRaises(UnicodeDecodeError):
            stream.finish()


class Boundaries(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(ge.decode_wire(b""), [])

    def test_only_bar(self):
        self.assertEqual(ge.decode_wire(b"|"), [[1, ["end"]]])

    def test_double_bar(self):
        self.assertEqual(ge.decode_wire(b"a||b|"),
                         [[2, ["cluster", "a"]], [2, ["end"]],
                          [3, ["end"]], [5, ["cluster", "b"]],
                          [5, ["end"]]])

    def test_leading_marks_start_their_own_cluster(self):
        self.assertEqual(ge.decode_wire("́a".encode()),
                         [[3, ["cluster", "́"]]])

    def test_flags_and_emoji_zwj(self):
        wire = "\U0001F3F3️‍\U0001F308|".encode()
        self.assertEqual(ge.decode_wire(wire),
                         [[len(wire), ["cluster", "\U0001F3F3️‍\U0001F308"]],
                          [len(wire), ["end"]]])

    def test_wire_echo_is_exact(self):
        wire = reference(17, 4)[0]
        stream = ge.GlyphStream(keep_wire=True)
        stream.feed(wire[:7])
        stream.feed(wire[7:])
        stream.finish()
        self.assertEqual(stream.wire, wire)


if __name__ == "__main__":
    unittest.main(verbosity=2)
