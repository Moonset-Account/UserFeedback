"""Independent reference implementation used only by the tests.

The reference re-derives every value from the IEEE-754-style definition using
exact :class:`fractions.Fraction` arithmetic.  Internally it works in *q
units* (the smallest subnormal q = 2**(1 - bias - M) is the unit), exactly
like the production package, but the grid and round-to-even rule are built
here from the mathematical definition instead of reusing production code, so
agreement is a genuine cross-check.
"""
from __future__ import annotations

from bisect import bisect_right
from fractions import Fraction

from minifloat_scan.format import FINITE, INF, INVALID, FloatValue


class RefFormat:
    """Fraction-defined mirror of :class:`MiniFloat`, evaluated in q units."""

    def __init__(self, exponent_bits: int, mantissa_bits: int) -> None:
        self.E = exponent_bits
        self.M = mantissa_bits
        self.bias = (1 << (exponent_bits - 1)) - 1
        self.max_exp = (1 << exponent_bits) - 1
        self.emax = self.max_exp - 1 - self.bias
        self.width = 1 + exponent_bits + mantissa_bits
        # 1/q as an exponent: a q-unit integer k has real value k * 2**(-p).
        self.p = self.bias + mantissa_bits - 1

        # Build the finite grid as q-unit integers, independently derived.
        entries: list[tuple[int, bool]] = []
        # Subnormals: k = m, m = 0 .. 2**M - 1; result LSB parity is m's.
        for m in range(1 << mantissa_bits):
            entries.append((m, m % 2 == 0))
        # Normals: k = s * 2**(exp_field - 1), s = 2**M | frac.
        if exponent_bits >= 2:
            for exp_field in range(1, self.max_exp):
                lsb_index = exp_field - 1
                for frac_bits in range(1 << mantissa_bits):
                    s = (1 << mantissa_bits) | frac_bits
                    k = s << (exp_field - 1)
                    even = ((k >> lsb_index) & 1) == 0
                    entries.append((k, even))
        entries.sort(key=lambda item: item[0])
        deduped: dict[int, bool] = {}
        for k, even in entries:
            deduped.setdefault(k, even)
        self._entries = list(deduped.items())
        self.grid: list[int] = [k for k, _ in self._entries]
        self.max_k: int = self.grid[-1]
        # Gap above the largest finite value, in q units.
        if len(self.grid) >= 2:
            top_gap = self.grid[-1] - self.grid[-2]
        elif mantissa_bits >= 1:
            top_gap = 1  # subnormal-only spacing
        else:
            top_gap = 2  # degenerate E=1, M=0: q itself is 2
        # Integer cutoff: exact integer sums >= T overflow to infinity.
        self.overflow_T = self.max_k + (top_gap >> 1) + (top_gap & 1)
        # Fraction view of the same grid, for independent value checking.
        self.fraction_grid = [Fraction(k, 1 << self.p) if self.p >= 0
                              else Fraction(k) * Fraction(2) ** (-self.p)
                              for k in self.grid]

    # ------------------------------------------------------------- decoding
    def decode(self, bits: str) -> FloatValue:
        assert len(bits) == self.width
        value = int(bits, 2)
        neg = bool(value >> (self.E + self.M))
        exp = (value >> self.M) & self.max_exp
        mant = value & ((1 << self.M) - 1)
        if exp == self.max_exp:
            assert mant == 0, "test inputs contain no NaN"
            return FloatValue.infinity(neg)
        if exp == 0:
            return FloatValue(FINITE, mant, neg)
        s = (1 << self.M) | mant
        k = s << (exp - 1)
        return FloatValue(FINITE, k, neg)

    def to_fraction(self, v: FloatValue) -> Fraction:
        if v.kind != FINITE or v.k == 0:
            return Fraction(0)
        mag = abs(v.k)
        if self.p >= 0:
            return Fraction(mag, 1 << self.p)
        return Fraction(mag) * Fraction(2) ** (-self.p)

    # -------------------------------------------------------------- rounding
    def _round_magnitude(self, k: int) -> tuple[int, bool]:
        """Round a non-negative exact q-unit integer; returns (k, overflow)."""
        if k in self.grid:
            return k, False
        if k >= self.overflow_T:
            return self.max_k, True
        if k > self.max_k:
            return self.max_k, False
        hi = bisect_right(self.grid, k)
        low_k, low_even = self._entries[hi - 1]
        high_k, high_even = self._entries[hi]
        d_low, d_high = k - low_k, high_k - k
        if d_low < d_high:
            return low_k, False
        if d_high < d_low:
            return high_k, False
        # Exact tie: the result with the even LSB at the local gap wins.
        return (low_k, False) if low_even else (high_k, False)

    # -------------------------------------------------------------- addition
    def add(self, a: FloatValue, b: FloatValue) -> FloatValue:
        if a.kind == INVALID or b.kind == INVALID:
            return FloatValue.invalid()
        if a.kind == INF or b.kind == INF:
            if a.kind == INF and b.kind == INF and a.negative != b.negative:
                return FloatValue.invalid()
            inf = a if a.kind == INF else b
            return FloatValue.infinity(inf.negative)

        if a.k == 0 and b.k == 0:
            return FloatValue.finite(0, a.negative and b.negative)
        if a.k == 0:
            return FloatValue.finite(abs(b.k), b.negative)
        if b.k == 0:
            return FloatValue.finite(abs(a.k), a.negative)

        ma, mb = abs(a.k), abs(b.k)
        if a.negative == b.negative:
            rounded, overflow = self._round_magnitude(ma + mb)
            if overflow:
                return FloatValue.infinity(a.negative)
            return FloatValue.finite(rounded, a.negative)
        if ma == mb:
            return FloatValue.finite(0, False)
        if ma > mb:
            magnitude, negative = ma - mb, a.negative
        else:
            magnitude, negative = mb - ma, b.negative
        rounded, overflow = self._round_magnitude(magnitude)
        if overflow:  # pragma: no cover - subtraction cannot grow magnitude
            return FloatValue.infinity(negative)
        return FloatValue.finite(rounded, negative)


def reference_scan(
    ref: RefFormat, rows: list[str], initial_bits: str | None = None
) -> list[FloatValue]:
    """Strictly sequential baseline scan in exact integer q-unit arithmetic."""
    acc = (
        ref.decode(initial_bits)
        if initial_bits is not None
        else FloatValue.finite(0, False)
    )
    out: list[FloatValue] = []
    for bits in rows:
        acc = ref.add(acc, ref.decode(bits))
        out.append(acc)
    return out
