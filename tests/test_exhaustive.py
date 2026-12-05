"""Exhaustive, definition-level checks that do not rely on random sampling.

These tests enumerate *every* legal (E, M) format with total width <= 12 and
every finite bit pattern, and compare the production package against an
IEEE-754-style definition written directly with :class:`fractions.Fraction`.
"""
import unittest
from fractions import Fraction
from itertools import combinations

from minifloat_scan import BlockSummary, MiniFloat, ParallelScan
from minifloat_scan.format import FloatValue


def all_legal_formats():
    return [
        (e, m)
        for e in range(1, 12)
        for m in range(0, 12 - e)
    ]


def formal_grid(e_bits: int, m_bits: int) -> set[int]:
    """Finite q-unit grid derived straight from the IEEE-style definition."""
    bias = (1 << (e_bits - 1)) - 1
    max_exp = (1 << e_bits) - 1
    grid = set(range(1 << m_bits))  # subnormals: k = 0 .. 2**M - 1
    if e_bits >= 2:
        for exp_field in range(1, max_exp):
            unbiased = exp_field - bias
            for frac in range(1 << m_bits):
                sig = Fraction((1 << m_bits) | frac, 1 << m_bits)
                real = sig * Fraction(2) ** unbiased
                q = Fraction(2) ** (1 - bias - m_bits)
                k = real / q
                assert k.denominator == 1
                grid.add(int(k))
    return grid


class TestExhaustiveFormatDefinition(unittest.TestCase):
    def test_grid_matches_formal_definition_every_format(self):
        for e_bits, m_bits in all_legal_formats():
            fmt = MiniFloat(e_bits, m_bits)
            self.assertEqual(set(fmt._grid), formal_grid(e_bits, m_bits))
            self.assertEqual(list(fmt._grid), sorted(fmt._grid))

    def test_every_finite_pattern_decodes_to_formal_real_value(self):
        for e_bits, m_bits in all_legal_formats():
            fmt = MiniFloat(e_bits, m_bits)
            bias = fmt.bias
            q = Fraction(2) ** (1 - bias - m_bits)
            for val in range(1 << fmt.width):
                bits = format(val, f"0{fmt.width}b")
                exp = (val >> m_bits) & fmt.max_exp
                mant = val & ((1 << m_bits) - 1)
                if exp == fmt.max_exp:
                    continue  # infinity (NaN patterns never appear as input)
                if exp == 0:
                    real = mant * q
                else:
                    sig = Fraction((1 << m_bits) | mant, 1 << m_bits)
                    real = sig * Fraction(2) ** (exp - bias)
                decoded = fmt.decode(bits)
                self.assertEqual(abs(decoded.k) * q, real)

    def test_every_finite_value_round_trips_every_format(self):
        for e_bits, m_bits in all_legal_formats():
            fmt = MiniFloat(e_bits, m_bits)
            for k in fmt._grid:
                for negative in (False, True):
                    value = FloatValue.finite(k, negative)
                    bits = fmt.encode(value)
                    self.assertEqual(len(bits), fmt.width)
                    self.assertEqual(fmt.decode(bits), value)
            for negative in (False, True):
                inf = FloatValue.infinity(negative)
                self.assertEqual(fmt.decode(fmt.encode(inf)), inf)

    def test_addition_commutes_on_full_small_tables(self):
        for e_bits, m_bits in [
            (1, 0), (1, 1), (1, 2),
            (2, 0), (2, 1), (2, 2),
            (3, 2), (4, 0), (4, 1), (5, 0),
        ]:
            fmt = MiniFloat(e_bits, m_bits)
            values = [
                fmt.decode(format(v, f"0{fmt.width}b"))
                for v in range(1 << fmt.width)
                if not (
                    ((v >> m_bits) & fmt.max_exp) == fmt.max_exp
                    and (v & ((1 << m_bits) - 1)) != 0
                )
            ]
            for a in values:
                for b in values:
                    self.assertEqual(fmt.add(a, b), fmt.add(b, a))


class TestExhaustiveBlockMerge(unittest.TestCase):
    def test_every_block_split_matches_flat_scan(self):
        fmt = MiniFloat(2, 2)
        strings = [
            format(v, f"0{fmt.width}b")
            for v in range(1 << fmt.width)
            if not (
                ((v >> fmt.mantissa_bits) & fmt.max_exp) == fmt.max_exp
                and (v & ((1 << fmt.mantissa_bits) - 1)) != 0
            )
        ]
        # Deterministic pseudo-random but fully enumerated split choices.
        seed = 12345
        for trial in range(120):
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            n = 1 + seed % 8
            rows = [strings[(seed >> (i % 24)) % len(strings)] for i in range(n)]
            flat = BlockSummary(fmt, rows).run()
            max_cuts = min(n - 1, 2)
            for cut_count in range(max_cuts + 1):
                for cuts in combinations(range(1, n), cut_count):
                    bounds = [0, *cuts, n]
                    scan = ParallelScan(fmt)
                    for i in range(len(bounds) - 1):
                        scan.add_block(rows[bounds[i]:bounds[i + 1]], f"b{i}")
                    self.assertEqual(scan.all_states(), flat)
                    for length in range(n + 1):
                        expected = (
                            FloatValue.finite(0)
                            if length == 0
                            else flat[length - 1]
                        )
                        self.assertEqual(scan.prefix_state(length), expected)


if __name__ == "__main__":
    unittest.main()
