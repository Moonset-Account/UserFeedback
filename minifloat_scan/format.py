"""A tiny, custom binary floating-point format with at most 12 total bits.

The format is parameterized by the caller:

* sign bit          : 1 bit
* exponent field    : ``exponent_bits`` (>= 1)
* mantissa field    : ``mantissa_bits`` (>= 0), stored without the hidden bit
* total width       : 1 + exponent_bits + mantissa_bits <= 12

Features required by the task:

* subnormal numbers (exponent field all zero, hidden bit = 0)
* positive and negative zero (exponent/mantissa fields all zero)
* positive and negative infinity
* round-to-nearest-even on every addition
* no NaN on input; the "infinity cancellation" invalid result is represented by
  a single canonical invalid bit pattern and *sticky*: every later result stays
  invalid.

All arithmetic is done with exact integer math: every finite representable
value is an integer multiple of the smallest subnormal
``q = 2 ** (1 - bias - M)``, so no host floating-point rounding is involved.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Final

# Value kinds.
FINITE: Final[str] = "finite"
INF: Final[str] = "inf"
INVALID: Final[str] = "invalid"


@dataclass(frozen=True)
class FloatValue:
    """An arithmetic value in the tiny format.

    * ``kind == FINITE``  : ``k`` is the signed significand in units of the
      smallest subnormal ``q``; the real value is ``k * q``.  ``k == 0`` with
      ``negative == True`` encodes negative zero.
    * ``kind == INF``     : signed infinity.
    * ``kind == INVALID``: the sticky invalid state (canonical NaN encoding).
    """

    kind: str
    k: int = 0
    negative: bool = False

    # -- constructors -------------------------------------------------------
    @staticmethod
    def finite(k: int, negative: bool = False) -> "FloatValue":
        if k == 0:
            return FloatValue(FINITE, 0, negative)
        return FloatValue(FINITE, -k if negative else k, negative)

    @staticmethod
    def infinity(negative: bool = False) -> "FloatValue":
        return FloatValue(INF, 0, negative)

    @staticmethod
    def invalid() -> "FloatValue":
        return FloatValue(INVALID, 0, False)

    @property
    def is_invalid(self) -> bool:
        return self.kind == INVALID

    @property
    def is_inf(self) -> bool:
        return self.kind == INF

    @property
    def is_finite(self) -> bool:
        return self.kind == FINITE

    @property
    def is_zero(self) -> bool:
        return self.kind == FINITE and self.k == 0


class MiniFloat:
    """A configured tiny floating-point format and its addition operator."""

    def __init__(self, exponent_bits: int, mantissa_bits: int) -> None:
        if not isinstance(exponent_bits, int) or not isinstance(
            mantissa_bits, int
        ):
            raise TypeError("exponent_bits and mantissa_bits must be ints")
        if exponent_bits < 1:
            raise ValueError("exponent_bits must be >= 1")
        if mantissa_bits < 0:
            raise ValueError("mantissa_bits must be >= 0")
        if 1 + exponent_bits + mantissa_bits > 12:
            raise ValueError(
                "total width (1 + exponent_bits + mantissa_bits) "
                "must not exceed 12"
            )
        self.exponent_bits: int = exponent_bits
        self.mantissa_bits: int = mantissa_bits
        self.width: int = 1 + exponent_bits + mantissa_bits
        self.bias: int = (1 << (exponent_bits - 1)) - 1
        self.max_exp: int = (1 << exponent_bits) - 1
        # Largest unbiased normal exponent.
        self.emax: int = self.max_exp - 1 - self.bias
        # q = 2**(1 - bias - M); represented as an integer scale 1/q where
        # possible (the only case where q itself is fractional is E=1, M=0,
        # which has no non-zero finite values anyway).
        q_shift = self.bias + mantissa_bits - 1
        self.q: float | int = 1 << q_shift if q_shift >= 0 else 2 ** (
            1 - self.bias - mantissa_bits
        )
        if exponent_bits >= 2:
            # In q-units a normal grid point is k = s * 2**(exp_field - 1),
            # so the largest finite k uses the largest s and exp_field.
            self.max_k: int = ((1 << (mantissa_bits + 1)) - 1) << (
                self.max_exp - 2
            )
            # Gap between the two largest finite grid points, in q-units.
            top_gap = 1 << (self.max_exp - 2)
        else:
            # E == 1: the all-ones exponent is reserved for inf/NaN, so all
            # finite values are subnormal: k = 0 .. 2**M - 1.
            self.max_k = (1 << mantissa_bits) - 1
            top_gap = 1
        half_gap = top_gap >> 1
        # Rounding cutoff in q-units: magnitudes >= T overflow to infinity.
        self._overflow_T: int = self.max_k + (half_gap if half_gap else 1)
        # Sorted non-negative finite representable values in q-units.
        if exponent_bits >= 2:
            # q = 2**(1-bias-M) absorbs the factor 2**M, so in q-units
            # k = s * 2**(exp_field - 1), s = 2**M | frac.
            normal = [
                ((1 << mantissa_bits) | m) << (exp_field - 1)
                for exp_field in range(1, self.max_exp)
                for m in range(1 << mantissa_bits)
            ]
        else:
            normal = []
        subnormal = list(range(1 << mantissa_bits))  # 0 .. 2**M - 1
        self._grid: tuple[int, ...] = tuple(sorted(set(subnormal + normal)))
        self._grid_set: frozenset[int] = frozenset(self._grid)

    # ------------------------------------------------------------------ repr
    def __repr__(self) -> str:
        return (
            f"MiniFloat(exponent_bits={self.exponent_bits}, "
            f"mantissa_bits={self.mantissa_bits})"
        )

    # ------------------------------------------------------------- bitstring
    def _check_width(self, bits: str) -> None:
        if len(bits) != self.width:
            raise ValueError(
                f"expected {self.width}-bit string, got {len(bits)} bits"
            )
        if any(ch not in "01" for ch in bits):
            raise ValueError("bit string may only contain '0' and '1'")

    def decode(self, bits: str) -> FloatValue:
        """Decode a raw bit string. Input never contains NaN per the contract."""
        self._check_width(bits)
        value = int(bits, 2)
        sign_neg = bool(value >> (self.exponent_bits + self.mantissa_bits))
        exp = (value >> self.mantissa_bits) & self.max_exp
        mant = value & ((1 << self.mantissa_bits) - 1)
        if exp == self.max_exp:
            if mant != 0:
                # The task guarantees inputs contain no NaN.
                raise ValueError("NaN inputs are not supported by the task")
            return FloatValue.infinity(sign_neg)
        if exp == 0:
            return FloatValue.finite(mant, sign_neg)
        # Normal: q absorbs 2**M, hence k = s * 2**(exp_field - 1).
        k = ((1 << self.mantissa_bits) | mant) << (exp - 1)
        return FloatValue.finite(k, sign_neg)

    def _encode_finite(self, k: int, negative: bool) -> str:
        sign = "1" if negative else "0"
        if k == 0:
            return sign + "0" * (self.exponent_bits + self.mantissa_bits)
        if self.exponent_bits == 1:
            # Only subnormal finite values exist.
            if k >= (1 << self.mantissa_bits):  # pragma: no cover - defensive
                raise ValueError("value not representable as finite")
            return sign + "0" + format(k, f"0{self.mantissa_bits}b")
        # Subnormal q-unit values are k = 0 .. 2**M - 1; the smallest normal
        # is k = 2**M (exp field 1).  When M == 0 there are no non-zero
        # subnormals, so this branch only runs for k == 0 handled above.
        if k < (1 << self.mantissa_bits):
            if self.mantissa_bits == 0:  # pragma: no cover - defensive
                raise ValueError("value not representable as subnormal")
            return (
                sign
                + "0" * self.exponent_bits
                + format(k, f"0{self.mantissa_bits}b")
            )
        # Normal: leading set bit position gives exp_field = lead - M + 1.
        lead = k.bit_length() - 1
        exp_field = lead - self.mantissa_bits + 1
        if not (1 <= exp_field < self.max_exp):  # pragma: no cover - defensive
            raise ValueError("value not representable as finite")
        if self.mantissa_bits == 0:
            # No fraction field: a normal is a pure power-of-two exponent.
            return sign + format(exp_field, f"0{self.exponent_bits}b")
        frac = (k >> (lead - self.mantissa_bits)) & (
            (1 << self.mantissa_bits) - 1
        )
        return (
            sign
            + format(exp_field, f"0{self.exponent_bits}b")
            + format(frac, f"0{self.mantissa_bits}b")
        )

    def encode(self, value: FloatValue) -> str:
        """Serialize a value to its raw width-bit bit string."""
        if value.kind == INVALID:
            if self.mantissa_bits >= 1:
                # Canonical invalid encoding: exponent all ones, mantissa LSB
                # set (a NaN pattern that never appears in valid input).
                return (
                    "0"
                    + "1" * self.exponent_bits
                    + "0" * (self.mantissa_bits - 1)
                    + "1"
                )
            # M == 0 has no NaN bit pattern in the format; document and use
            # the all-ones string as a sentinel (state itself stays separate).
            return "1" * self.width
        if value.kind == INF:
            return (
                ("1" if value.negative else "0")
                + "1" * self.exponent_bits
                + "0" * self.mantissa_bits
            )
        return self._encode_finite(abs(value.k), value.negative)

    def encode_zero(self, negative: bool = False) -> str:
        return ("1" if negative else "0") + "0" * (
            self.exponent_bits + self.mantissa_bits
        )

    # -------------------------------------------------------------- rounding
    def _round_positive(self, x: int) -> tuple[int, bool]:
        """Round a non-negative exact q-unit magnitude with round-to-even.

        Returns ``(rounded_k, overflow)``.
        """
        if x in self._grid_set:
            return (x, False)
        if x >= self._overflow_T:
            return (self.max_k, True)
        # Above the largest finite grid point but below the overflow cutoff:
        # no upper neighbor exists, so round back down to the max finite.
        if x > self.max_k:
            return (self.max_k, False)
        # Find the bracketing representable values (grid is small, <= 4096).
        hi = bisect_right(self._grid, x)
        low, high = self._grid[hi - 1], self._grid[hi]
        d_low, d_high = x - low, high - x
        if d_low < d_high:
            return (low, False)
        if d_high < d_low:
            return (high, False)
        # Exact tie: choose the grid value whose LSB at the local gap is 0
        # (the even result in round-to-nearest-even).
        tie_bit = (high - low).bit_length() - 1
        chosen = low if ((low >> tie_bit) & 1) == 0 else high
        return (chosen, False)

    # -------------------------------------------------------------- addition
    def add(self, a: FloatValue, b: FloatValue) -> FloatValue:
        """Baseline addition: exact sum then one round-to-nearest-even."""
        if a.kind == INVALID or b.kind == INVALID:
            return FloatValue.invalid()
        if a.kind == INF and b.kind == INF:
            if a.negative != b.negative:
                # +inf + -inf (or reverse): invalid, and it stays sticky.
                return FloatValue.invalid()
            return FloatValue.infinity(a.negative)
        if a.kind == INF:
            return FloatValue.infinity(a.negative)
        if b.kind == INF:
            return FloatValue.infinity(b.negative)

        # Signed zero handling (IEEE 754 sign rules for RNE addition).
        if a.k == 0 and b.k == 0:
            return FloatValue.finite(0, a.negative and b.negative)
        if a.k == 0:
            return FloatValue.finite(abs(b.k), b.negative)
        if b.k == 0:
            return FloatValue.finite(abs(a.k), a.negative)

        ma, mb = abs(a.k), abs(b.k)
        if a.negative == b.negative:
            # Same sign: magnitudes add, sign is preserved.
            magnitude = ma + mb
            rounded, overflow = self._round_positive(magnitude)
            if overflow:
                return FloatValue.infinity(a.negative)
            return FloatValue.finite(rounded, a.negative)
        # Opposite signs: magnitudes subtract; the larger operand's sign wins.
        if ma == mb:
            # Exact cancellation of equal magnitudes: positive zero.
            return FloatValue.finite(0, False)
        if ma > mb:
            magnitude, negative = ma - mb, a.negative
        else:
            magnitude, negative = mb - ma, b.negative
        rounded, overflow = self._round_positive(magnitude)
        if overflow:  # pragma: no cover - subtraction cannot grow magnitude
            return FloatValue.infinity(negative)
        return FloatValue.finite(rounded, negative)
