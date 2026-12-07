"""Tests for finite-slice intersection queries (step reuse detection)."""

from __future__ import annotations

import math
import random
import unittest

from lcg_substreams import AffineGenerator, Intersection, Substream, intersection


def brute_force_intersection(a: Substream, b: Substream) -> tuple[int, int, int] | None:
    """Oracle: enumerate both small slices and look for shared global steps."""
    steps_a = [a.start + a.step * i for i in range(a.length or 0)]
    steps_b = [b.start + b.step * i for i in range(b.length or 0)]
    common = set(steps_a) & set(steps_b)
    if not common:
        return None
    earliest = min(common)
    return earliest, steps_a.index(earliest), steps_b.index(earliest)


class IntersectionBasicsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.g = AffineGenerator(26, 7, 100, 3)

    def test_simple_meeting_point(self) -> None:
        a = Substream(self.g, 0, 6, 1000)
        b = Substream(self.g, 4, 10, 1000)
        result = a.intersection(b)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.as_tuple(), (24, 4, 2))
        self.assertEqual(result.value, self.g.state_at(24))
        self.assertEqual(a[result.index_a], result.value)
        self.assertEqual(b[result.index_b], result.value)

    def test_symmetry_swaps_indices(self) -> None:
        a = Substream(self.g, 5, 7, 40)
        b = Substream(self.g, 12, 9, 40)
        ab = intersection(a, b)
        ba = intersection(b, a)
        self.assertIsNotNone(ab)
        assert ab is not None
        self.assertEqual(ba, Intersection(
            step=ab.step, index_a=ab.index_b, index_b=ab.index_a, value=ab.value
        ))
        self.assertEqual(ba.as_tuple(), (ab.step, ab.index_b, ab.index_a))

    def test_contained_slice_uses_offset(self) -> None:
        a = Substream(self.g, 0, 1, 100)
        b = Substream(self.g, 17, 1, 20)
        result = intersection(a, b)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.as_tuple(), (17, 17, 0))

    def test_no_intersection_when_lattices_miss(self) -> None:
        a = Substream(self.g, 0, 4, 30)
        b = Substream(self.g, 2, 4, 30)
        self.assertIsNone(intersection(a, b))
        a = Substream(self.g, 0, 4, 10)  # steps 0..36
        b = Substream(self.g, 40, 4, 10)  # starts after a ends
        self.assertIsNone(intersection(a, b))

    def test_empty_slices_give_none(self) -> None:
        a = Substream(self.g, 0, 1, 0)
        b = Substream(self.g, 0, 1, 10)
        self.assertIsNone(intersection(a, b))

    def test_negative_stride_slices(self) -> None:
        a = Substream(self.g, 60, -5, 10)  # steps 60,55,...,15
        b = Substream(self.g, 15, 5, 5)  # steps 15,20,25,30,35
        result = intersection(a, b)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.step, 15)
        self.assertEqual(result.index_a, 9)
        self.assertEqual(result.index_b, 0)
        self.assertEqual(a[9], b[0])
        self.assertEqual(result.value, self.g.state_at(15))

        c = Substream(self.g, 50, -2, 10)  # 50,48,...,32
        d = Substream(self.g, 31, 2, 10)  # 31,33,...,49 -> odd, misses
        self.assertIsNone(intersection(c, d))

    def test_equal_values_at_distinct_steps_are_not_reuse(self) -> None:
        # This recurrence has period 25 after a pre-period; steps 1 and 26
        # (and 1 + 25k / 26 + 25k) produce identical values.  Slices below
        # share no global step, so the query must report no intersection even
        # though every produced value collides.
        a = Substream(self.g, 1, 25, 20)   # 1, 26, 51, ...
        b = Substream(self.g, 26, 25, 20)  # 26, 51, ...
        self.assertEqual(a[0], b[0])
        self.assertEqual(b[0], self.g.state_at(26))
        result = intersection(a, b)
        # Here they genuinely do share steps 26, 51, ...; the earliest is 26.
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.as_tuple(), (26, 1, 0))

        # Shift by one lattice position so the step sets are disjoint but the
        # value sequences are still identical.
        c = Substream(self.g, 1, 25, 1)   # only step 1
        d = Substream(self.g, 26, 25, 1)  # only step 26
        self.assertEqual(c[0], d[0])
        self.assertIsNone(intersection(c, d))

        e = Substream(self.g, 1, 1, 25)    # steps 1..25
        f = Substream(self.g, 26, 1, 25)   # steps 26..50, same values
        for i in range(25):
            self.assertEqual(e[i], f[i])
        self.assertIsNone(intersection(e, f))

    def test_distinct_generators_rejected(self) -> None:
        other = AffineGenerator(26, 7, 100, 4)
        with self.assertRaises(ValueError):
            intersection(Substream(self.g, 0, 1, 10), Substream(other, 0, 1, 10))
        with self.assertRaises(ValueError):
            intersection(Substream(self.g, 0), Substream(self.g, 0, 1, 10))
        with self.assertRaises(TypeError):
            intersection(self.g, Substream(self.g, 0, 1, 10))  # type: ignore[arg-type]

    def test_intersection_needs_steps_not_values(self) -> None:
        # Cycles of period 25 repeat values at steps offset by 25, but the two
        # step windows here are disjoint, so there is no reuse.
        a = Substream(self.g, 1, 1, 25)
        b = Substream(self.g, 26, 1, 25)
        self.assertEqual(list(a), list(b))
        self.assertIsNone(intersection(a, b))

        # Same lattice, but the windows do not overlap in time.
        c = Substream(self.g, 0, 5, 10)   # 0..45
        d = Substream(self.g, 50, 5, 10)  # 50..95
        self.assertIsNone(intersection(c, d))


class IntersectionOracleTests(unittest.TestCase):
    def test_random_small_slices_against_brute_force(self) -> None:
        rng = random.Random(20261208)
        generators = [
            AffineGenerator(26, 7, 100, 3),
            AffineGenerator(13, 5, 97, 1),
            AffineGenerator(1, 10, 100, 7),
            AffineGenerator(123456789, 987654321, 2 ** 61 - 1, 42),
            AffineGenerator(2, 3, 64, 41),
        ]
        for g in generators:
            for _ in range(60):
                a = Substream(g, rng.randrange(0, 200), rng.randrange(1, 30), rng.randrange(0, 40))
                b = Substream(g, rng.randrange(0, 200), rng.randrange(1, 30), rng.randrange(0, 40))
                expected = brute_force_intersection(a, b)
                got = intersection(a, b)
                with self.subTest(a=repr(a), b=repr(b)):
                    if expected is None:
                        self.assertIsNone(got)
                    else:
                        self.assertIsNotNone(got)
                        assert got is not None
                        self.assertEqual(got.as_tuple(), expected)
                        self.assertEqual(got.value, g.state_at(expected[0]))

    def test_random_negative_stride_slices_against_brute_force(self) -> None:
        rng = random.Random(7)
        g = AffineGenerator(26, 7, 100, 3)
        for _ in range(80):
            stride = -rng.randrange(1, 20)
            length = rng.randrange(1, 20)
            lowest_step = rng.randrange(0, 120)
            start = lowest_step - stride * (length - 1)
            a = Substream(g, start, stride, length)
            b = Substream(g, rng.randrange(0, 200), rng.randrange(1, 25), rng.randrange(0, 30))
            expected = brute_force_intersection(a, b)
            got = intersection(a, b)
            with self.subTest(a=repr(a), b=repr(b)):
                if expected is None:
                    self.assertIsNone(got)
                else:
                    assert got is not None
                    self.assertEqual(got.as_tuple(), expected)
                    self.assertEqual(a[got.index_a], g.state_at(expected[0]))
                    self.assertEqual(b[got.index_b], g.state_at(expected[0]))


class BigStepIntersectionTests(unittest.TestCase):
    """Intersection queries with tens-of-digit starts and lengths."""

    def setUp(self) -> None:
        self.g = AffineGenerator(26, 7, 100, 3)
        self.base = 10 ** 55

    def check(self, a: Substream, b: Substream, step: int, index_a: int, index_b: int) -> None:
        result = intersection(a, b)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.as_tuple(), (step, index_a, index_b))
        self.assertEqual(a.start + a.step * index_a, step)
        self.assertEqual(b.start + b.step * index_b, step)
        self.assertEqual(result.value, self.g.state_at(step))
        self.assertEqual(a[index_a], b[index_b])
        # Earliest: the previous shared step on the common lattice is outside
        # at least one slice, so no smaller common step can exist.
        common_lattice = a.step * b.step // math.gcd(a.step, b.step)
        previous = step - common_lattice
        if previous >= 0:
            self.assertFalse(
                a.contains_global(previous) and b.contains_global(previous),
                msg=f"step {previous} would be an earlier intersection",
            )

    def test_huge_hit_with_huge_lengths(self) -> None:
        a = Substream(self.g, self.base, 10 ** 30, 10 ** 20)
        b = Substream(self.g, self.base + 3 * 10 ** 30, 8 * 10 ** 30, 10 ** 20)
        self.check(a, b, self.base + 3 * 10 ** 30, 3, 0)

    def test_huge_hit_beyond_first_lattice_point(self) -> None:
        a = Substream(self.g, self.base + 1, 7, 10 ** 18)
        b = Substream(self.g, self.base + 12, 11, 10 ** 18)
        # 7i + base + 1 = 11j + base + 12 -> 7i - 11j = 11 -> i = 11, j = 6
        self.check(a, b, self.base + 1 + 77, 11, 6)

    def test_huge_disjoint_ranges(self) -> None:
        a = Substream(self.g, self.base, 10 ** 30, 10 ** 15)
        b = Substream(self.g, self.base + 10 ** 45, 10 ** 30, 10 ** 15)
        self.assertIsNone(intersection(a, b))

    def test_huge_disjoint_lattices(self) -> None:
        a = Substream(self.g, self.base, 10 ** 31 + 2, 10 ** 15)
        b = Substream(self.g, self.base + 1, 10 ** 31, 10 ** 15)
        # gcd(10**31 + 2, 10**31) is 2, and the offset 1 is odd, so the two
        # lattices never share a step.
        self.assertIsNone(intersection(a, b))

    def test_huge_hit_at_very_large_local_index(self) -> None:
        # Intersections sitting at local indices with tens of digits must be
        # reached exactly, without iterating over the slices.
        offset = 3 * 10 ** 30
        a = Substream(self.g, self.base, 1, 10 ** 45)
        b = Substream(self.g, self.base + offset, 1, 10 ** 45)
        self.check(a, b, self.base + offset, offset, 0)

        # strides 2 and 3, huge offset: 2 i - 3 j = d with d = 2*10**44 + 1.
        # j must be odd; j = 1 gives i = 10**44 + 2, a huge local index.
        d = 2 * 10 ** 44 + 1
        a = Substream(self.g, self.base, 2, 10 ** 45)
        b = Substream(self.g, self.base + d, 3, 10 ** 45)
        self.check(a, b, self.base + 2 * (10 ** 44 + 2), 10 ** 44 + 2, 1)

    def test_huge_hit_with_coprime_strides(self) -> None:
        # gcd(7, 11) == 1, so a common step exists on every 77-step lattice.
        a = Substream(self.g, self.base, 7, 10 ** 30)
        b = Substream(self.g, self.base + 8, 11, 10 ** 30)
        # 7 i - 11 j = 8 -> i = 9, j = 5 gives 63 == 8 + 55.
        self.check(a, b, self.base + 63, 9, 5)

    def test_huge_hit_requires_sliding_past_negative_index(self) -> None:
        # a's window sits entirely after b's start; the raw congruence answer
        # has a negative b-index and must be slid forward on both lattices.
        a = Substream(self.g, self.base + 10 ** 20, 10, 10 ** 25)
        b = Substream(self.g, self.base, 25, 10 ** 25)
        # 10**20 + 10 i must be divisible by 25; smallest such i is 3.
        offset = 10 ** 20
        i = next(trial for trial in range(5) if (offset + 10 * trial) % 25 == 0)
        j = (offset + 10 * i) // 25
        self.check(a, b, self.base + offset + 10 * i, i, j)

        # Small explicit slide: 4 i = 10 + 6 j.  The raw solution i=1 lands at
        # j=-1, before b's window, so the solver must advance to i=4, j=1.
        a = Substream(self.g, self.base, 4, 10 ** 25)
        b = Substream(self.g, self.base + 10, 6, 10 ** 25)
        self.check(a, b, self.base + 16, 4, 1)

    def test_slide_matches_brute_force_window(self) -> None:
        # a = 0,4,8,...; b = 100,106,...  Raw residue i=1 would give a negative
        # b-index, so the solver slides to the first joint step 100 (i=25, j=0).
        a = Substream(self.g, 0, 4, 100)
        b = Substream(self.g, 100, 6, 100)
        result = intersection(a, b)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.step, 100)
        self.assertEqual(result.index_a, 25)
        self.assertEqual(result.index_b, 0)
        self.assertEqual(a[25], b[0])

    def test_100_digit_strides_solved_in_closed_form(self) -> None:
        p = 10 ** 100 + 7
        q = 10 ** 100 + 9
        delta = 5 * 10 ** 99 + 11
        inverse = pow(p % q, -1, q)
        index_a = (delta * inverse) % q
        index_b = (p * index_a - delta) // q
        a = Substream(self.g, self.base, p, q * 2)
        b = Substream(self.g, self.base + delta, q, q * 2)
        self.check(a, b, self.base + p * index_a, index_a, index_b)



if __name__ == "__main__":
    unittest.main()
