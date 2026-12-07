"""Core implementation for randomly addressable affine-recurrence substreams."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from math import gcd
from typing import Iterator, Optional, Tuple, Union


def _as_int(value: object, name: str) -> int:
    """Coerce an integer-like object, rejecting floats and strings."""
    if isinstance(value, bool):  # bool is an int subclass; accepting it is harmless
        return int(value)
    try:
        result = operator.index(value)
    except TypeError:
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}") from None
    return result


class AffineGenerator:
    """Integer affine recurrence with O(log n) jump-ahead.

    ``x(n + 1) = (multiplier * x(n) + increment) mod modulus``

    The modulus may be any positive integer.  In particular it need not be
    prime and ``multiplier - 1`` need not be invertible: jumping ahead is done
    by composing the affine map with itself (binary exponentiation), not by a
    geometric-series formula that would require division.
    """

    __slots__ = ("_multiplier", "_increment", "_modulus", "_seed")

    def __init__(
        self,
        multiplier: int,
        increment: int,
        modulus: int,
        seed: int = 0,
    ) -> None:
        multiplier = _as_int(multiplier, "multiplier")
        increment = _as_int(increment, "increment")
        modulus = _as_int(modulus, "modulus")
        seed = _as_int(seed, "seed")
        if modulus <= 0:
            raise ValueError("modulus must be a positive integer")
        self._modulus = modulus
        self._multiplier = multiplier % modulus
        self._increment = increment % modulus
        self._seed = seed % modulus

    # ------------------------------------------------------------------ props
    @property
    def multiplier(self) -> int:
        return self._multiplier

    @property
    def increment(self) -> int:
        return self._increment

    @property
    def modulus(self) -> int:
        return self._modulus

    @property
    def seed(self) -> int:
        return self._seed

    @property
    def parameters(self) -> Tuple[int, int, int, int]:
        """Canonical identity of the sequence: (multiplier, increment, modulus, seed)."""
        return (self._multiplier, self._increment, self._modulus, self._seed)

    # ----------------------------------------------------------- state access
    def jump_coefficients(self, steps: int) -> Tuple[int, int]:
        """Return ``(a, c)`` such that applying the recurrence ``steps`` times is
        equivalent to ``x -> (a * x + c) mod modulus``.

        ``steps`` must be non-negative.  The returned pair is derived by
        repeated squaring of the affine map, so arbitrary-precision step
        numbers (tens or hundreds of digits) cost only O(log steps) modular
        multiplications.
        """
        steps = _as_int(steps, "steps")
        if steps < 0:
            raise ValueError("steps must be non-negative")
        modulus = self._modulus
        res_a, res_c = 1 % modulus, 0
        base_a, base_c = self._multiplier, self._increment
        n = steps
        while n:
            if n & 1:
                # Apply the accumulated map first, then the current base map.
                res_a, res_c = (base_a * res_a) % modulus, (base_a * res_c + base_c) % modulus
            base_a, base_c = (
                (base_a * base_a) % modulus,
                (base_a * base_c + base_c) % modulus,
            )
            n >>= 1
        return res_a, res_c

    def state_at(self, step: int, seed: Optional[int] = None) -> int:
        """Return the generator state at non-negative global ``step``.

        With the default ``seed`` this is the state after ``step`` transitions
        from the generator's seed.  A different starting state can be supplied
        explicitly.  This is direct state recovery: no intermediate sequence is
        materialised.
        """
        step = _as_int(step, "step")
        if step < 0:
            raise ValueError("step must be non-negative")
        coeff_a, coeff_c = self.jump_coefficients(step)
        if seed is None:
            origin = self._seed
        else:
            origin = _as_int(seed, "seed") % self._modulus
        return (coeff_a * origin + coeff_c) % self._modulus

    def advance(self, state: int, steps: int = 1) -> int:
        """Advance an arbitrary state by ``steps`` transitions."""
        state = _as_int(state, "state")
        coeff_a, coeff_c = self.jump_coefficients(_as_int(steps, "steps"))
        return (coeff_a * state + coeff_c) % self._modulus

    def cycle_length(self) -> Optional[int]:
        """Exact period of the sequence starting from this generator's seed.

        Returns the length of the eventual cycle, or ``None`` when the seed is
        on a pre-period (a rho-shaped orbit).  This is a convenience query for
        small moduli and is intentionally not used by jump/intersection code.
        """
        modulus = self._modulus
        tortoise = self._seed
        hare = self.advance(self._seed, 1)
        power = lam = 1
        while tortoise != hare:
            if power == lam:
                tortoise = hare
                power *= 2
                lam = 0
            hare = self.advance(hare, 1)
            lam += 1
            if lam > modulus:  # safety guard; unreachable for well-formed input
                return None
        mu = 0
        tortoise = hare = self._seed
        for _ in range(lam):
            hare = self.advance(hare, 1)
        while tortoise != hare:
            tortoise = self.advance(tortoise, 1)
            hare = self.advance(hare, 1)
            mu += 1
        return lam if mu == 0 else None

    def __repr__(self) -> str:
        return (
            "AffineGenerator(multiplier={0}, increment={1}, modulus={2}, seed={3})".format(
                self._multiplier, self._increment, self._modulus, self._seed
            )
        )


def _normalise_slice(item: slice, length: int) -> Tuple[int, int, int]:
    """Equivalent of ``slice.indices`` that keeps arbitrary-precision integers."""
    start = item.start
    stop = item.stop
    stride = item.step
    if stride is None:
        stride = 1
    else:
        stride = _as_int(stride, "slice step")
        if stride == 0:
            raise ValueError("slice step cannot be zero")
    if start is None:
        start = length - 1 if stride < 0 else 0
    else:
        start = _as_int(start, "slice start")
        if start < 0:
            start += length
            if start < 0:
                start = -1 if stride < 0 else 0
        elif start >= length:
            start = length - 1 if stride < 0 else length
    if stop is None:
        stop = -1 if stride < 0 else length
    else:
        stop = _as_int(stop, "slice stop")
        if stop < 0:
            stop += length
            if stop < 0:
                stop = -1 if stride < 0 else 0
        elif stop >= length:
            stop = length - 1 if stride < 0 else length
    return start, stop, stride


def _range_count(start: int, stop: int, stride: int) -> int:
    """Number of integers in ``range(start, stop, stride)``.

    Unlike ``len(range(...))`` this never overflows ``Py_ssize_t``, so tens- or
    hundreds-of-digit slice lengths are supported.
    """
    if stride > 0:
        if start >= stop:
            return 0
        return (stop - start + stride - 1) // stride
    if start <= stop:
        return 0
    return (start - stop + (-stride) - 1) // (-stride)


class Substream:
    """A slice of global generator steps.

    Local index ``i`` maps to global step ``start + step * i``.  ``length`` may
    be ``None`` for an unbounded stream.  Slicing a substream yields another
    substream whose step is the product of the two strides and whose origin is
    moved without enumerating any values.
    """

    __slots__ = ("_generator", "_start", "_step", "_length")

    def __init__(
        self,
        generator: AffineGenerator,
        start: int,
        step: int = 1,
        length: Optional[int] = None,
    ) -> None:
        if not isinstance(generator, AffineGenerator):
            raise TypeError("generator must be an AffineGenerator")
        start = _as_int(start, "start")
        step = _as_int(step, "step")
        if length is not None:
            length = _as_int(length, "length")
            if length < 0:
                raise ValueError("length must be non-negative or None")
        if start < 0:
            raise ValueError("start global step must be non-negative")
        if step == 0:
            raise ValueError("step must be non-zero")
        if step < 0:
            if length is None:
                raise ValueError("an unbounded substream requires a positive step")
            if length > 0 and start + step * (length - 1) < 0:
                raise ValueError("negative step leaves non-negative global steps")
        self._generator = generator
        self._start = start
        self._step = step
        self._length = length

    # ---------------------------------------------------------------- building
    @classmethod
    def full(cls, generator: AffineGenerator) -> "Substream":
        """Unbounded substream of every global step from zero."""
        return cls(generator, 0)

    # ------------------------------------------------------------------ props
    @property
    def generator(self) -> AffineGenerator:
        return self._generator

    @property
    def start(self) -> int:
        return self._start

    @property
    def step(self) -> int:
        return self._step

    @property
    def length(self) -> Optional[int]:
        return self._length

    @property
    def stop(self) -> Optional[int]:
        """Exclusive global bound: ``start + step * length`` (may descend)."""
        if self._length is None:
            return None
        return self._start + self._step * self._length

    def __len__(self) -> int:
        if self._length is None:
            raise TypeError("unbounded substream has no len()")
        return self._length

    def __repr__(self) -> str:
        return "Substream(start={0}, step={1}, length={2})".format(
            self._start, self._step, self._length
        )

    # ---------------------------------------------------------------- indexing
    def _local_index(self, index: int) -> int:
        index = _as_int(index, "index")
        if index < 0:
            if self._length is None:
                raise IndexError("negative index on an unbounded substream")
            index += self._length
        if index < 0 or (self._length is not None and index >= self._length):
            raise IndexError("substream index out of range")
        return index

    def global_index(self, index: int) -> int:
        """Map a local (possibly negative) index to its global step."""
        return self._start + self._step * self._local_index(index)

    def local_index_of(self, global_step: int) -> int:
        """Return the local index for a global step contained in this slice."""
        global_step = _as_int(global_step, "global_step")
        delta = global_step - self._start
        if delta % self._step != 0:
            raise ValueError("global step is not on this substream's lattice")
        index = delta // self._step
        if index < 0 or (self._length is not None and index >= self._length):
            raise ValueError("global step is outside this substream's range")
        return index

    def contains_global(self, global_step: int) -> bool:
        try:
            self.local_index_of(global_step)
        except ValueError:
            return False
        return True

    def value_at(self, index: int) -> int:
        """Value at local ``index``, jumping directly to the global step."""
        return self._generator.state_at(self.global_index(index))

    def value_at_global(self, global_step: int) -> int:
        """Value at a global step that lies inside this slice."""
        if not self.contains_global(global_step):
            raise ValueError("global step is outside this substream")
        return self._generator.state_at(global_step)

    def __getitem__(self, item: Union[int, slice]) -> Union[int, "Substream"]:
        if isinstance(item, slice):
            return self._slice(item)
        return self.value_at(item)

    def _slice(self, item: slice) -> "Substream":
        if self._length is not None:
            start, stop, stride = _normalise_slice(item, self._length)
            count = _range_count(start, stop, stride)
        else:
            # Unbounded: only non-negative, forward, near-anchored slices have
            # a well-defined answer without a hypothetical end.
            if item.step is not None and item.step < 0:
                raise ValueError("negative slice step on an unbounded substream")
            if item.start is not None and item.start < 0:
                raise ValueError("negative slice start on an unbounded substream")
            if item.stop is not None and item.stop < 0:
                raise ValueError("negative slice stop on an unbounded substream")
            start = 0 if item.start is None else item.start
            stride = 1 if item.step is None else item.step
            if stride <= 0:
                raise ValueError("slice step must be positive here")
            stop = item.stop
            count = None if stop is None else _range_count(start, stop, stride)
        new_start = self._start + self._step * start
        if count == 0 and new_start < 0:
            # An empty slice has no meaningful origin; keep it a legal one.
            new_start = self._start
        return Substream(
            self._generator,
            new_start,
            self._step * stride,
            count,
        )

    def __iter__(self) -> Iterator[int]:
        # A while loop rather than range(): lengths may exceed Py_ssize_t.
        i = 0
        length = self._length
        while length is None or i < length:
            yield self._generator.state_at(self._start + self._step * i)
            i += 1

    def values(self, limit: Optional[int] = None) -> Iterator[int]:
        """Iterate values, optionally stopping after ``limit`` items."""
        if limit is None:
            yield from self
            return
        limit = _as_int(limit, "limit")
        if limit < 0:
            raise ValueError("limit must be non-negative")
        length = self._length
        if length is not None and limit > length:
            limit = length
        i = 0
        while i < limit:
            yield self._generator.state_at(self._start + self._step * i)
            i += 1

    # ------------------------------------------------------------ intersection
    def intersection(self, other: "Substream") -> Optional["Intersection"]:
        return intersection(self, other)


@dataclass(frozen=True)
class Intersection:
    """Earliest global step shared by two finite substreams.

    ``index_a`` and ``index_b`` are the respective local indices.  Reuse is
    decided solely from step-number arithmetic: equal values reached at two
    different steps are never reported as an intersection.
    """

    step: int
    index_a: int
    index_b: int
    value: int

    def as_tuple(self) -> Tuple[int, int, int]:
        return (self.step, self.index_a, self.index_b)


def _same_sequence(a: Substream, b: Substream) -> bool:
    return a.generator.parameters == b.generator.parameters


def _forward_view(s: Substream) -> Tuple[int, int, int, bool]:
    """Return ``(origin, stride, length, mirrored)`` for a finite substream.

    ``stride`` is always positive and ``origin`` is the lowest global step in
    the slice.  When ``mirrored`` is true the slice descends, so the local
    index of a forward position ``j`` is ``length - 1 - j``.
    """
    if s.length is None:  # pragma: no cover - callers check this first
        raise ValueError("forward view requires a finite substream")
    if s.step > 0:
        return s.start, s.step, s.length, False
    origin = s.start + s.step * (s.length - 1)
    return origin, -s.step, s.length, True


def intersection(a: Substream, b: Substream) -> Optional[Intersection]:
    """Find the earliest common global step of two finite substreams.

    The query is answered with gcd-based congruence arithmetic in
    O(log(values)) time; neither sequence is expanded.  Both slices must be
    finite and describe the same recurrence; negative strides are accepted.
    """
    if not isinstance(a, Substream) or not isinstance(b, Substream):
        raise TypeError("intersection expects two Substream instances")
    if a.length is None or b.length is None:
        raise ValueError("intersection requires finite-length substreams")
    if not _same_sequence(a, b):
        raise ValueError("substreams belong to different generator sequences")
    if a.length == 0 or b.length == 0:
        return None

    origin_a, stride_a, length_a, mirror_a = _forward_view(a)
    origin_b, stride_b, length_b, mirror_b = _forward_view(b)
    offset = origin_b - origin_a

    common = gcd(stride_a, stride_b)
    if offset % common:
        return None

    # Solve origin_a + stride_a * i == origin_b (mod stride_b) for i.
    # Dividing through by the gcd makes the coefficient invertible.
    reduced_b = stride_b // common
    if reduced_b == 1:
        residue = 0
    else:
        inverse = pow(stride_a // common, -1, reduced_b)
        residue = ((offset // common) * inverse) % reduced_b

    # ``i`` is a forward position inside slice ``a``.  ``j`` is the matching
    # forward position inside slice ``b``.  Every candidate is i + k*reduced_b.
    def match_at(position: int) -> Tuple[int, int]:
        other_position = (origin_a + stride_a * position - origin_b) // stride_b
        return position, other_position

    position_a, position_b = match_at(residue)

    # Slide forward until slice b also contains the shared step.  Because both
    # strides are positive this only moves to larger global steps, so the first
    # accepted candidate is the earliest intersection.
    if position_b < 0:
        needed = (-position_b + (stride_a // common) - 1) // (stride_a // common)
        position_a += needed * reduced_b
        position_b += needed * (stride_a // common)

    if position_a >= length_a or position_b >= length_b:
        return None

    step = origin_a + stride_a * position_a
    if origin_b + stride_b * position_b != step:  # internal invariant
        raise AssertionError("intersection arithmetic produced inconsistent positions")

    index_a = length_a - 1 - position_a if mirror_a else position_a
    index_b = length_b - 1 - position_b if mirror_b else position_b
    if a.start + a.step * index_a != step or b.start + b.step * index_b != step:
        raise AssertionError("intersection indices do not map back to the shared step")

    return Intersection(
        step=step,
        index_a=index_a,
        index_b=index_b,
        value=a.generator.state_at(step),
    )
