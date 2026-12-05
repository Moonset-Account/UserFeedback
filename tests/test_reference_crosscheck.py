"""Property-style cross checks against an independent Fraction reference.

Synthetic random rows (fixed seeds, no external data) are scanned both by the
production integer implementation and by a separately derived exact-rational
implementation; the two must agree row by row across many formats, block
splits, initial values and sticky-invalid scenarios.
"""
import random
import unittest

from minifloat_scan import BlockSummary, MiniFloat, ParallelScan
from minifloat_scan.format import FINITE, INF, FloatValue

from tests.reference import RefFormat, reference_scan

FORMATS = [
    (1, 0), (1, 1), (1, 2),
    (2, 0), (2, 1), (2, 2),
    (3, 2), (3, 3),
    (4, 3), (4, 4),
    (5, 4), (6, 3), (8, 3),
]


def random_bitstring(rng: random.Random, fmt: MiniFloat) -> str:
    """A legal input row: never a NaN bit pattern (all-ones exponent with a
    non-zero mantissa)."""
    while True:
        bits = "".join(rng.choice("01") for _ in range(fmt.width))
        value = int(bits, 2)
        exp = (value >> fmt.mantissa_bits) & fmt.max_exp
        mant = value & ((1 << fmt.mantissa_bits) - 1)
        if not (exp == fmt.max_exp and mant != 0):
            return bits


def random_legal_initial(
    rng: random.Random, fmt: MiniFloat
) -> FloatValue:
    # Pick any finite grid point or an infinity; never the invalid state.
    k = rng.choice(fmt._grid)
    if rng.random() < 0.2:
        return FloatValue.infinity(rng.random() < 0.5)
    if k == 0:
        return FloatValue.finite(0, rng.random() < 0.5)
    return FloatValue.finite(k, rng.random() < 0.5)


class TestAgainstFractionReference(unittest.TestCase):
    def assertValuesEqual(self, got: FloatValue, expected: FloatValue,
                          fmt: MiniFloat) -> None:
        # Compare by kind, sign and (for finite values) exact q-unit integer.
        self.assertEqual(got.kind, expected.kind)
        if got.kind == FINITE:
            self.assertEqual(got.k, expected.k)
            self.assertEqual(got.negative, expected.negative)
        elif got.kind == INF:
            self.assertEqual(got.negative, expected.negative)

    def test_random_scans_all_formats(self):
        rng = random.Random(20261206)
        for e_bits, m_bits in FORMATS:
            fmt = MiniFloat(e_bits, m_bits)
            ref = RefFormat(e_bits, m_bits)
            self.assertEqual(fmt.width, ref.width)
            for _ in range(40):
                n = rng.randint(1, 24)
                rows = [random_bitstring(rng, fmt) for _ in range(n)]
                # Production flat scan.
                prod = BlockSummary(fmt, rows).run()
                ref_states = reference_scan(ref, rows)
                self.assertEqual(len(prod), n)
                for got, expected in zip(prod, ref_states):
                    self.assertValuesEqual(got, expected, fmt)

    def test_random_block_splits_match_flat_scan(self):
        rng = random.Random(424242)
        for e_bits, m_bits in ((2, 2), (3, 3), (4, 3), (5, 4), (8, 3)):
            fmt = MiniFloat(e_bits, m_bits)
            ref = RefFormat(e_bits, m_bits)
            for _ in range(25):
                n = rng.randint(2, 30)
                rows = [random_bitstring(rng, fmt) for _ in range(n)]
                cut = sorted(rng.sample(range(1, n), rng.randint(1, min(3, n - 1))))
                bounds = [0] + cut + [n]
                scan = ParallelScan(fmt)
                for i in range(len(bounds) - 1):
                    scan.add_block(rows[bounds[i]:bounds[i + 1]], f"b{i}")
                flat = BlockSummary(fmt, rows).run()
                merged = scan.all_states()
                self.assertEqual(merged, flat)
                # Every prefix query must equal the flat prefix.
                for length in range(n + 1):
                    self.assertEqual(
                        scan.prefix_state(length),
                        FloatValue.finite(0) if length == 0
                        else flat[length - 1],
                    )
                # And the reference agrees.
                for got, expected in zip(merged, reference_scan(ref, rows)):
                    self.assertValuesEqual(got, expected, fmt)

    def test_random_scans_with_legal_initial_values(self):
        rng = random.Random(909090)
        for e_bits, m_bits in ((2, 1), (3, 2), (4, 3), (6, 3)):
            fmt = MiniFloat(e_bits, m_bits)
            ref = RefFormat(e_bits, m_bits)
            for _ in range(30):
                n = rng.randint(1, 20)
                rows = [random_bitstring(rng, fmt) for _ in range(n)]
                initial = random_legal_initial(rng, fmt)
                initial_bits = fmt.encode(initial)
                prod = BlockSummary(fmt, rows).run(initial)
                ref_states = reference_scan(ref, rows, initial_bits)
                for got, expected in zip(prod, ref_states):
                    self.assertValuesEqual(got, expected, fmt)

    def test_sticky_invalid_under_random_cancellations(self):
        rng = random.Random(7777)
        fmt = MiniFloat(4, 3)
        ref = RefFormat(4, 3)
        for _ in range(50):
            n = rng.randint(4, 20)
            rows = [random_bitstring(rng, fmt) for _ in range(n)]
            # Force an opposite-sign infinity pair somewhere.  If the running
            # accumulator at that point is already +inf, the pair cancels at
            # pos+1; otherwise +inf just propagates until -inf cancels it.
            pos = rng.randint(0, n - 2)
            rows[pos] = "01111000"
            rows[pos + 1] = "11111000"
            prod = BlockSummary(fmt, rows).run()
            ref_states = reference_scan(ref, rows)
            # An invalid state must always appear, at or after the pair, and
            # once entered it must remain invalid for every later row.
            invalid_rows = [
                i for i, v in enumerate(prod) if v.kind == "invalid"
            ]
            self.assertTrue(invalid_rows)
            first = invalid_rows[0]
            self.assertGreaterEqual(first, pos)
            self.assertTrue(
                all(v.kind == "invalid" for v in prod[first:])
            )
            for got, expected in zip(prod, ref_states):
                self.assertValuesEqual(got, expected, fmt)

    def test_forced_cancellation_at_known_position(self):
        # Deterministic case: build a prefix that ends exactly at +inf, then
        # place -inf so the cancellation row is known up front.
        fmt = MiniFloat(4, 3)
        ref = RefFormat(4, 3)
        rows = [
            "00000001", "00000010", "00000100",  # finite subnormals -> 7
            "01111000",  # +inf at row 3
            "11111000",  # -inf cancels at row 4 -> invalid
            "00000001", "01111000",
        ]
        prod = BlockSummary(fmt, rows).run()
        ref_states = reference_scan(ref, rows)
        self.assertEqual(prod[3], FloatValue.infinity(False))
        self.assertEqual(prod[4], FloatValue.invalid())
        self.assertTrue(all(v.kind == "invalid" for v in prod[4:]))
        for got, expected in zip(prod, ref_states):
            self.assertEqual(got.kind, expected.kind)
            if got.kind == FINITE:
                self.assertEqual(got.k, expected.k)

    def test_bitstring_round_trip_matches_state(self):
        rng = random.Random(31337)
        fmt = MiniFloat(4, 3)
        rows = [random_bitstring(rng, fmt) for _ in range(30)]
        scan = ParallelScan(fmt)
        scan.add_block(rows[:12], "a")
        scan.add_block(rows[12:], "b")
        for length in range(1, 31):
            state = scan.prefix_state(length)
            bits = scan.prefix_bitstring(length)
            if state.kind != "invalid":
                self.assertEqual(fmt.decode(bits), state)
            else:
                self.assertEqual(bits, fmt.encode(FloatValue.invalid()))


if __name__ == "__main__":
    unittest.main()
