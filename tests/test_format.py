"""Tests for the tiny float format: layout, subnormals, zeros, infinities
and round-to-nearest-even addition (all on synthetic, offline data)."""
import unittest

from minifloat_scan import MiniFloat
from minifloat_scan.format import FINITE, INF, INVALID, FloatValue


class TestFormatConstruction(unittest.TestCase):
    def test_width_limit(self):
        MiniFloat(8, 3)  # total 12, allowed
        MiniFloat(4, 7)
        with self.assertRaises(ValueError):
            MiniFloat(8, 4)  # total 13
        with self.assertRaises(ValueError):
            MiniFloat(0, 3)
        with self.assertRaises(ValueError):
            MiniFloat(4, -1)
        with self.assertRaises(TypeError):
            MiniFloat(4.0, 3)  # type: ignore[arg-type]

    def test_e4m3_constants(self):
        fmt = MiniFloat(4, 3)
        self.assertEqual(fmt.width, 8)
        self.assertEqual(fmt.bias, 7)
        # q = 2**(1 - 7 - 3) = 2**-9; stored as the integer scale 1/q.
        self.assertEqual(fmt.q, 1 << 9)
        # Largest real finite value is 240; in q-units that is k = 122880.
        self.assertEqual(fmt.max_k, 240 * (1 << 9))
        # 8 subnormal entries (k = 0..7) plus 112 normal entries.
        self.assertEqual(len(fmt._grid), 8 + 112)
        self.assertEqual(fmt._grid[0], 0)
        self.assertEqual(fmt._grid[-1], 122880)

    def test_degenerate_e1_formats(self):
        fmt = MiniFloat(1, 1)  # 3 bits: 0, +/-subnormal, +/-inf
        self.assertEqual(fmt.max_k, 1)
        self.assertEqual([k for k in fmt._grid], [0, 1])
        fmt0 = MiniFloat(1, 0)  # 2 bits: +/-0 and +/-inf only
        self.assertEqual(fmt0.max_k, 0)
        self.assertEqual(list(fmt0._grid), [0])


class TestE4M3DecodeEncode(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def test_zeros(self):
        self.assertEqual(self.fmt.decode("00000000"), FloatValue.finite(0))
        neg_zero = self.fmt.decode("10000000")
        self.assertTrue(neg_zero.is_zero)
        self.assertTrue(neg_zero.negative)
        self.assertEqual(self.fmt.encode_zero(), "00000000")
        self.assertEqual(self.fmt.encode_zero(True), "10000000")
        # Round trip.
        for bits in ("00000000", "10000000"):
            self.assertEqual(self.fmt.encode(self.fmt.decode(bits)), bits)

    def test_subnormal_round_trip(self):
        # Smallest subnormal: k = 1.
        v = self.fmt.decode("00000001")
        self.assertEqual(v, FloatValue.finite(1))
        self.assertEqual(self.fmt.encode(v), "00000001")
        # Largest subnormal: k = 7.
        v = self.fmt.decode("00000111")
        self.assertEqual(v, FloatValue.finite(7))
        self.assertEqual(self.fmt.encode(v), "00000111")

    def test_smallest_normal(self):
        # exp field 1, fraction 0 -> k = 8, bit string 00001000.
        v = self.fmt.decode("00001000")
        self.assertEqual(v, FloatValue.finite(8))
        self.assertEqual(self.fmt.encode(v), "00001000")

    def test_infinities(self):
        pos_inf = self.fmt.decode("01111000")
        neg_inf = self.fmt.decode("11111000")
        self.assertEqual(pos_inf, FloatValue.infinity(False))
        self.assertEqual(neg_inf, FloatValue.infinity(True))
        self.assertEqual(self.fmt.encode(pos_inf), "01111000")
        self.assertEqual(self.fmt.encode(neg_inf), "11111000")

    def test_nan_input_rejected(self):
        with self.assertRaises(ValueError):
            self.fmt.decode("01111001")

    def test_width_validation(self):
        with self.assertRaises(ValueError):
            self.fmt.decode("0000")
        with self.assertRaises(ValueError):
            self.fmt.decode("000000000")
        with self.assertRaises(ValueError):
            self.fmt.decode("0000000x")

    def test_all_finite_bitstrings_round_trip(self):
        for exp in range(0, 15):
            for mant in range(8):
                if exp == 15 and mant != 0:
                    continue
                bits = "0" + format(exp, "04b") + format(mant, "03b")
                value = self.fmt.decode(bits)
                if value.kind != INF:
                    self.assertEqual(self.fmt.encode(value), bits)


class TestE4M3Rounding(unittest.TestCase):
    def setUp(self):
        self.fmt = MiniFloat(4, 3)

    def f(self, k: int, neg: bool = False) -> FloatValue:
        if k == 0:
            return FloatValue.finite(0, neg)
        return FloatValue(FINITE, -k if neg else k, neg)

    def test_exact_representable_sum(self):
        # 16 + 8 = 24, both normal grid points.
        self.assertEqual(
            self.fmt.add(self.f(16), self.f(8)), self.f(24)
        )

    def test_no_ties_inside_unit_spaced_subnormal_region(self):
        # The subnormal grid k=0..7 is unit spaced, so every integer sum
        # there is an exact grid point and is never rounded.
        self.assertEqual(self.fmt.add(self.f(4), self.f(3)), self.f(7))
        # 7 + 2 = 9 is likewise an exact grid point (gap-2 region but the
        # integer 9 itself is representable): no rounding occurs.
        self.assertEqual(self.fmt.add(self.f(7), self.f(2)), self.f(9))

    def test_tie_rounds_to_even_normal_region(self):
        # The grid holds every integer, so ties happen at half-integer exact
        # sums.  16 + 11 = 27: halfway between 26 (odd LSB) and 28 (even) -> 28.
        self.assertEqual(self.fmt.add(self.f(16), self.f(11)), self.f(28))
        # 16 + 9 = 25: halfway between 24 (even LSB) and 26 (odd) -> 24.
        self.assertEqual(self.fmt.add(self.f(16), self.f(9)), self.f(24))
        # Larger-gap tie: in the gap-4 region, 96 + 18 = 114 is halfway
        # between 112 (even LSB at the gap scale) and 116 (odd) -> 112.
        self.assertEqual(
            self.fmt.add(self.f(96), self.f(18)), self.f(112)
        )

    def test_non_tie_rounds_nearest(self):
        # 16 + 12 = 28 exactly representable.
        self.assertEqual(self.fmt.add(self.f(16), self.f(12)), self.f(28))

    def test_overflow_cutoff(self):
        s = 512  # 1/q for E4M3
        # max finite real value 240 -> k = 122880; top gap 16 -> k 8192;
        # overflow cutoff real 248 -> k = 126976.
        self.assertEqual(self.fmt.max_k, 240 * s)
        self.assertEqual(self.fmt._overflow_T, 248 * s)
        # real 120 + 120 = 240, itself a grid point: stays finite.
        self.assertEqual(
            self.fmt.add(self.f(120 * s), self.f(120 * s)),
            self.f(240 * s),
        )
        # 240 + 4 = 244 < T -> rounds back down to the max finite 240.
        self.assertEqual(
            self.fmt.add(self.f(240 * s), self.f(4 * s)),
            self.f(240 * s),
        )
        # 240 + 8 = 248 == T, an even tie between max finite and infinity
        # -> infinity.
        self.assertEqual(
            self.fmt.add(self.f(240 * s), self.f(8 * s)),
            FloatValue.infinity(False),
        )

    def test_negative_overflow(self):
        s = 512
        self.assertEqual(
            self.fmt.add(
                self.f(240 * s, True), self.f(8 * s, True)
            ),
            FloatValue.infinity(True),
        )

    def test_signed_zero_rules(self):
        self.assertEqual(
            self.fmt.add(FloatValue.finite(0), FloatValue.finite(0)),
            FloatValue.finite(0, False),
        )
        self.assertEqual(
            self.fmt.add(
                FloatValue.finite(0, True), FloatValue.finite(0, True)
            ),
            FloatValue.finite(0, True),
        )
        self.assertEqual(
            self.fmt.add(
                FloatValue.finite(0, True), FloatValue.finite(0, False)
            ),
            FloatValue.finite(0, False),
        )
        # zero + finite keeps the finite value and its sign.
        self.assertEqual(
            self.fmt.add(FloatValue.finite(0, True), self.f(5, True)),
            self.f(5, True),
        )

    def test_exact_cancellation_gives_positive_zero(self):
        result = self.fmt.add(self.f(40, True), self.f(40, False))
        self.assertTrue(result.is_zero)
        self.assertFalse(result.negative)

    def test_infinity_arithmetic_and_sticky_invalid(self):
        inf = FloatValue.infinity()
        ninf = FloatValue.infinity(True)
        # Same sign infinity.
        self.assertEqual(self.fmt.add(inf, self.f(960)), inf)
        self.assertEqual(self.fmt.add(ninf, self.f(10, True)), ninf)
        # Opposite sign cancellation -> invalid.
        invalid = self.fmt.add(inf, ninf)
        self.assertEqual(invalid, FloatValue.invalid())
        # Sticky: everything afterwards stays invalid.
        self.assertEqual(
            self.fmt.add(invalid, self.f(1)), FloatValue.invalid()
        )
        self.assertEqual(
            self.fmt.add(self.f(1), invalid), FloatValue.invalid()
        )
        self.assertEqual(
            self.fmt.add(invalid, inf), FloatValue.invalid()
        )

    def test_invalid_canonical_bitstring(self):
        bits = self.fmt.encode(FloatValue.invalid())
        self.assertEqual(bits, "01111001")
        self.assertEqual(len(bits), self.fmt.width)


class TestOtherWidths(unittest.TestCase):
    def test_e1m1_grid_and_addition(self):
        fmt = MiniFloat(1, 1)
        one = fmt.decode("001")  # k = 1
        self.assertEqual(one, FloatValue.finite(1))
        # 1 + 1 = 2 >= T (=2) -> +inf.
        self.assertEqual(fmt.add(one, one), FloatValue.infinity())
        # Subnormal round trip for the negative value.
        self.assertEqual(fmt.encode(fmt.decode("101")), "101")
        self.assertEqual(fmt.encode(FloatValue.infinity(True)), "110")

    def test_e1m0_only_zeros_and_infinities(self):
        fmt = MiniFloat(1, 0)
        self.assertEqual(fmt.decode("00"), FloatValue.finite(0))
        self.assertEqual(fmt.decode("01"), FloatValue.infinity())
        result = fmt.add(FloatValue.infinity(), FloatValue.infinity(True))
        self.assertEqual(result.kind, INVALID)

    def test_twelve_bit_format(self):
        fmt = MiniFloat(8, 3)
        self.assertEqual(fmt.width, 12)
        v = fmt.decode("000000001000")  # smallest normal, k = 8
        self.assertEqual(v.k, 8)
        # Two smallest subnormals sum to k=2.
        self.assertEqual(
            fmt.add(FloatValue.finite(1), FloatValue.finite(1)),
            FloatValue.finite(2),
        )

    def test_mantissa_zero_format(self):
        fmt = MiniFloat(4, 0)  # 5-bit float, no fraction bits
        self.assertEqual(fmt.width, 5)
        # q = 2**(1-7-0) = 2**-6; subnormal only holds k=0, then normals
        # k = 1, 2, 4, ... in q-units (real values 1/64, 2/64, 4/64, ...).
        self.assertEqual(fmt._grid[:5], (0, 1, 2, 4, 8))
        # k=8 + k=8 = k=16 exactly (real 1/8 + 1/8 = 1/4).
        self.assertEqual(
            fmt.add(FloatValue.finite(8), FloatValue.finite(8)),
            FloatValue.finite(16),
        )


if __name__ == "__main__":
    unittest.main()
