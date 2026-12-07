"""Tests for Substream slicing, indexing and direct jump recovery."""

from __future__ import annotations

import unittest

from lcg_substreams import AffineGenerator, Substream


def naive_states(g: AffineGenerator, count: int) -> list[int]:
    states = [g.seed]
    for _ in range(count):
        states.append((g.multiplier * states[-1] + g.increment) % g.modulus)
    return states


class SubstreamConstructionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.g = AffineGenerator(26, 7, 100, 3)

    def test_global_and_local_mapping(self) -> None:
        s = Substream(self.g, 5, 3, 10)
        self.assertEqual(s.global_index(0), 5)
        self.assertEqual(s.global_index(9), 32)
        self.assertEqual(s.global_index(-1), 32)
        self.assertEqual(s.local_index_of(5), 0)
        self.assertEqual(s.local_index_of(32), 9)
        for bad in (4, 6, 33, -1):
            with self.subTest(bad=bad):
                self.assertFalse(s.contains_global(bad))
                with self.assertRaises(ValueError):
                    s.local_index_of(bad)

    def test_index_bounds(self) -> None:
        s = Substream(self.g, 5, 3, 10)
        with self.assertRaises(IndexError):
            s[10]
        with self.assertRaises(IndexError):
            s[-11]
        self.assertEqual(s[-1], s[9])

    def test_invalid_construction(self) -> None:
        with self.assertRaises(ValueError):
            Substream(self.g, -1, 1, 5)
        with self.assertRaises(ValueError):
            Substream(self.g, 0, 0, 5)
        with self.assertRaises(ValueError):
            Substream(self.g, 0, 1, -1)
        with self.assertRaises(ValueError):
            Substream(self.g, 3, -2, None)
        with self.assertRaises(ValueError):
            Substream(self.g, 3, -2, 5)  # would run below step 0
        with self.assertRaises(TypeError):
            Substream("not a generator", 0, 1, 5)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            len(Substream(self.g, 0))

    def test_unbounded_basics(self) -> None:
        s = Substream(self.g, 4, 7, None)
        self.assertIsNone(s.stop)
        values = list(s.values(5))
        states = naive_states(self.g, 200)
        self.assertEqual(values, [states[4 + 7 * i] for i in range(5)])
        with self.assertRaises(IndexError):
            s[-1]

    def test_full_constructor(self) -> None:
        s = Substream.full(self.g)
        self.assertEqual((s.start, s.step, s.length), (0, 1, None))
        self.assertEqual(s[3], self.g.state_at(3))


class SlicingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.g = AffineGenerator(26, 7, 100, 3)
        self.states = naive_states(self.g, 2000)

    def assert_matches_global(self, s: Substream, expected_start: int, expected_step: int) -> None:
        for i in range(len(s)):
            self.assertEqual(s[i], self.states[expected_start + expected_step * i])

    def test_simple_slice_metadata(self) -> None:
        s = Substream(self.g, 2, 3, 100)
        sub = s[4:40:2]
        self.assertEqual((sub.start, sub.step, sub.length), (14, 6, 18))
        self.assert_matches_global(sub, 14, 6)
        self.assertEqual(sub[5], s[14])

    def test_slice_with_defaults_and_negative_bounds(self) -> None:
        s = Substream(self.g, 7, 5, 50)
        self.assertEqual(s[:].start, 7)
        self.assertEqual(s[:].stop, 7 + 5 * 50)
        sub = s[-10:]
        self.assertEqual((sub.start, sub.step, sub.length), (7 + 5 * 40, 5, 10))
        self.assert_matches_global(sub, 207, 5)
        sub = s[-10:-2]
        self.assertEqual((sub.start, sub.length), (207, 8))
        self.assertEqual(len(s[100:200]), 0)
        self.assertEqual(s[10:5].length, 0)

    def test_slice_with_negative_stride(self) -> None:
        s = Substream(self.g, 3, 2, 20)
        sub = s[::-1]
        self.assertEqual((sub.start, sub.step, sub.length), (3 + 2 * 19, -2, 20))
        self.assertEqual(sub[0], s[19])
        self.assert_matches_global(sub, 41, -2)
        sub = s[10:2:-2]
        self.assertEqual((sub.start, sub.step, sub.length), (23, -4, 4))
        self.assert_matches_global(sub, 23, -4)

    def test_reslicing_twice_composes(self) -> None:
        s = Substream(self.g, 11, 9, 1000)
        sub = s[5:200:7][3:100:4]
        self.assertEqual(sub.start, 11 + 9 * (5 + 3 * 7))
        self.assertEqual(sub.step, 9 * 7 * 4)
        expected = (11 + 9 * (5 + 3 * 7), 9 * 7 * 4)
        self.assert_matches_global(sub, *expected)
        sub2 = sub[2:-2]
        self.assert_matches_global(sub2, sub.start + sub.step * 2, sub.step)

    def test_slice_of_unbounded_stream(self) -> None:
        s = Substream(self.g, 6, 4, None)
        sub = s[10:30:5]
        self.assertEqual((sub.start, sub.step, sub.length), (46, 20, 4))
        self.assertEqual(sub[1], self.g.state_at(66))
        sub = s[10:]
        self.assertEqual((sub.start, sub.step, sub.length), (46, 4, None))
        with self.assertRaises(ValueError):
            s[::-1]

    def test_descending_substream_iteration(self) -> None:
        s = Substream(self.g, 41, -2, 5)
        self.assertEqual(list(s), [self.states[41 - 2 * i] for i in range(5)])

    def test_huge_start_and_stride_jump_directly(self) -> None:
        # Tens of digits: values must be recovered without expanding the range.
        g = AffineGenerator(26, 7, 100, 3)
        huge = 10 ** 40
        s = Substream(g, huge, huge + 1, 3)
        self.assertEqual(s[0], g.state_at(huge))
        self.assertEqual(s[1], g.state_at(2 * huge + 1))
        self.assertEqual(s[2], g.state_at(3 * huge + 2))
        self.assertEqual(s[1], g.advance(s[0], huge + 1))
        # Slicing keeps exact big-integer arithmetic.
        sub = s[1:3]
        self.assertEqual(sub.start, 2 * huge + 1)
        self.assertEqual(sub[0], s[1])

    def test_slice_indices_match_python_list_semantics(self) -> None:
        ss = Substream(self.g, 5, 2, 13)
        cases = [
            slice(None),
            slice(2, 9),
            slice(None, None, -1),
            slice(8, 2, -2),
            slice(-3, -1),
            slice(100, 200),
            slice(10, 5),
            slice(-100, -80),
            slice(5, 5),
            slice(-2, -100, -3),
        ]
        positions = list(range(13))
        for sl in cases:
            with self.subTest(sl=sl):
                expected = positions[sl]
                sub = ss[sl]
                self.assertEqual(sub.length, len(expected))
                self.assertEqual(sub.step, 2 * (sl.step or 1))
                if expected:
                    self.assertEqual(sub.start, 5 + 2 * expected[0])
                    self.assertEqual(list(sub), [ss[i] for i in expected])

    def test_slice_fuzz_matches_list_semantics(self) -> None:
        import random

        rng = random.Random(99)
        for _ in range(400):
            length = rng.randrange(0, 30)
            s = Substream(self.g, 3, 5, length)
            start = rng.choice([None, rng.randrange(-40, 40)])
            stop = rng.choice([None, rng.randrange(-40, 40)])
            stride = rng.choice([None, rng.randrange(-5, 6) or 1])
            item = slice(start, stop, stride)
            expected = list(range(length))[item]
            sub = s[item]
            self.assertEqual(sub.length, len(expected))
            if expected:
                self.assertEqual(sub.start, 3 + 5 * expected[0])
                self.assertEqual(sub.step, 5 * (stride or 1))
                self.assertEqual([s[i] for i in expected], list(sub))

    def test_huge_slice_metadata_without_len(self) -> None:
        # Slices with tens-of-digit lengths work without len(); only .length
        # carries the count, since len() must fit Py_ssize_t.
        huge = 10 ** 40
        s = Substream(self.g, 10 ** 60, 7, huge)
        sub = s[2:huge - 3:5]
        self.assertEqual(sub.start, 10 ** 60 + 14)
        self.assertEqual(sub.step, 35)
        self.assertEqual(sub.length, (huge - 5) // 5)
        descending = s[::-3]
        self.assertEqual(descending.step, -21)
        self.assertEqual(descending.length, (huge + 2) // 3)
        self.assertEqual(descending.start, s.global_index(huge - 1))

    def test_value_helpers_agree(self) -> None:
        s = Substream(self.g, 7, 4, 20)
        for i in range(20):
            self.assertEqual(s.value_at(i), s.value_at_global(s.global_index(i)))
            self.assertEqual(s[i], self.g.state_at(s.global_index(i)))
        with self.assertRaises(ValueError):
            s.value_at_global(8)  # off-lattice
        with self.assertRaises(ValueError):
            s.value_at_global(7 + 4 * 20)  # past the end
        self.assertEqual(s.value_at_global(11), s[1])

    def test_disjoint_slices_of_the_lattice(self) -> None:
        s = Substream(self.g, 0, 5, 4)
        self.assertEqual(list(s), [self.states[0], self.states[5], self.states[10], self.states[15]])
        self.assertEqual(list(s[2:]), [self.states[10], self.states[15]])
        self.assertEqual(list(s[:2]), [self.states[0], self.states[5]])


class CycleLengthTests(unittest.TestCase):
    def test_purely_periodic_and_pre_period(self) -> None:
        cases = [
            # prime modulus, invertible multiplier: pure cycle from the seed
            (13, 5, 97, 1, True),
            # composite modulus with non-invertible multiplier: rho orbit
            (26, 7, 100, 3, False),
            (2, 3, 64, 41, False),
            # multiplier 0 makes the seed a transient point: rho orbit
            (0, 9, 17, 4, False),
        ]
        for multiplier, increment, modulus, seed, pure in cases:
            g = AffineGenerator(multiplier, increment, modulus, seed)
            lam = g.cycle_length()
            with self.subTest(modulus=modulus, multiplier=multiplier):
                if pure:
                    self.assertIsNotNone(lam)
                    assert lam is not None
                    self.assertEqual(g.state_at(lam), g.seed)
                    for k in range(1, lam):
                        self.assertNotEqual(g.state_at(k), g.seed)
                else:
                    self.assertIsNone(lam)


if __name__ == "__main__":
    unittest.main()
