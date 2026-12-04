"""Independent exact rational random-number bands ("tapes").

Each decoding *use* has its own :class:`RationalTape` so that proposal
draws, acceptance draws, residual-correction draws and bonus-target draws
never share a cursor.  A tape is an ordered list of exact rational values in
``[0, 1)``; the decoder is therefore a deterministic function of the two
trees, the block length, the terminator and the four tapes.

Cursors are part of the decoder checkpoint and can be restored, which makes
it possible to save/resume after any decision inside a block.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .rational import Fraction, as_fraction

PURPOSE_DRAFT = "draft"
PURPOSE_ACCEPT = "accept"
PURPOSE_CORRECT = "correct"
PURPOSE_BONUS = "bonus"
PURPOSES: tuple[str, ...] = (
    PURPOSE_DRAFT,
    PURPOSE_ACCEPT,
    PURPOSE_CORRECT,
    PURPOSE_BONUS,
)


class TapeError(RuntimeError):
    """Base class for tape errors."""


class TapeExhaustedError(TapeError):
    """A tape needed another rational draw but its band is finished."""


class RationalTape:
    """A finite, ordered band of rational uniform draws with a cursor."""

    def __init__(self, name: str, values: Iterable[object]):
        if not isinstance(name, str) or not name:
            raise TapeError("tape name must be a non-empty string")
        self.name = name
        self._values: list[Fraction] = []
        for i, value in enumerate(values):
            f = as_fraction(value)
            if f < Fraction(0) or f >= Fraction(1):
                raise TapeError(
                    f"tape {name!r} value #{i} = {f} is outside [0, 1)"
                )
            self._values.append(f)
        self.cursor = 0

    # -- basic access ----------------------------------------------------

    @property
    def length(self) -> int:
        return len(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def values(self) -> tuple[Fraction, ...]:
        return tuple(self._values)

    def remaining(self) -> int:
        return len(self._values) - self.cursor

    def draw(self) -> Fraction:
        """Consume and return the next rational draw."""
        if self.cursor >= len(self._values):
            raise TapeExhaustedError(
                f"tape {self.name!r} exhausted: cursor={self.cursor}, "
                f"length={len(self._values)}"
            )
        value = self._values[self.cursor]
        self.cursor += 1
        return value

    def peek(self) -> Fraction:
        if self.cursor >= len(self._values):
            raise TapeExhaustedError(
                f"tape {self.name!r} exhausted at cursor {self.cursor}"
            )
        return self._values[self.cursor]

    # -- cursor control (used by checkpoint restore) --------------------

    def seek(self, cursor: int) -> None:
        cursor = int(cursor)
        if not 0 <= cursor <= len(self._values):
            raise TapeError(
                f"tape {self.name!r}: cannot seek to cursor {cursor} "
                f"(length {len(self._values)})"
            )
        self.cursor = cursor

    def reset(self) -> None:
        self.cursor = 0

    def cursor_state(self) -> int:
        return self.cursor

    def restore_cursor(self, cursor: int) -> None:
        self.seek(cursor)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"RationalTape(name={self.name!r}, length={len(self)}, cursor={self.cursor})"


@dataclass
class Tapes:
    """The four purpose-independent bands used by one decoder run."""

    draft: RationalTape
    accept: RationalTape
    correct: RationalTape
    bonus: RationalTape

    def __post_init__(self) -> None:
        for purpose, tape in zip(PURPOSES, (self.draft, self.accept, self.correct, self.bonus)):
            if not isinstance(tape, RationalTape):
                raise TapeError(f"tapes.{purpose} must be a RationalTape")

    def by_purpose(self, purpose: str) -> RationalTape:
        mapping = {
            PURPOSE_DRAFT: self.draft,
            PURPOSE_ACCEPT: self.accept,
            PURPOSE_CORRECT: self.correct,
            PURPOSE_BONUS: self.bonus,
        }
        try:
            return mapping[purpose]
        except KeyError as exc:
            raise TapeError(f"unknown tape purpose {purpose!r}") from exc

    def cursors(self) -> dict[str, int]:
        return {
            PURPOSE_DRAFT: self.draft.cursor,
            PURPOSE_ACCEPT: self.accept.cursor,
            PURPOSE_CORRECT: self.correct.cursor,
            PURPOSE_BONUS: self.bonus.cursor,
        }

    def restore_cursors(self, cursors: Mapping[str, int]) -> None:
        for purpose in PURPOSES:
            if purpose in cursors:
                self.by_purpose(purpose).restore_cursor(int(cursors[purpose]))

    @classmethod
    def from_values(
        cls,
        *,
        draft: Iterable[object] = (),
        accept: Iterable[object] = (),
        correct: Iterable[object] = (),
        bonus: Iterable[object] = (),
    ) -> "Tapes":
        """Build a :class:`Tapes` bundle from raw rational value sequences."""
        return cls(
            RationalTape(PURPOSE_DRAFT, draft),
            RationalTape(PURPOSE_ACCEPT, accept),
            RationalTape(PURPOSE_CORRECT, correct),
            RationalTape(PURPOSE_BONUS, bonus),
        )

    @classmethod
    def synthetic(
        cls,
        *,
        draft_count: int = 8,
        accept_count: int = 8,
        correct_count: int = 4,
        bonus_count: int = 4,
        modulus: int = 97,
        seed: int = 1234567,
    ) -> "Tapes":
        """Deterministic local-synthetic bands (no RNG / network / files).

        Each band is generated by a fixed linear congruential generator and
        mapped to exact fractions ``numerator / modulus`` in ``[0, 1)``.
        The generator is deterministic, so runs are reproducible.
        """
        return cls(
            RationalTape(PURPOSE_DRAFT, _band_values(draft_count, modulus, seed, 1)),
            RationalTape(PURPOSE_ACCEPT, _band_values(accept_count, modulus, seed + 101, 2)),
            RationalTape(PURPOSE_CORRECT, _band_values(correct_count, modulus, seed + 202, 3)),
            RationalTape(PURPOSE_BONUS, _band_values(bonus_count, modulus, seed + 303, 5)),
        )


def _lcg_numbers(count: int, modulus: int, seed: int, multiplier: int = 1103515245) -> list[int]:
    state = seed & 0x7FFFFFFF
    out: list[int] = []
    for _ in range(count):
        state = (state * multiplier + 12345) & 0x7FFFFFFF
        out.append(state % modulus)
    return out


def _band_values(count: int, modulus: int, seed: int, salt: int) -> list[Fraction]:
    if modulus <= 1:
        raise TapeError("synthetic tape modulus must be >= 2")
    # Interior grid values (n+1)/(modulus+1) in (0, 1): no exact 0/1 draws,
    # which keeps the synthetic property runs away from measure-zero ties.
    return [Fraction(n + 1, modulus + 1) for n in _lcg_numbers(count, modulus, seed + salt)]


def grid_tape(name: str, denominator: int, *, midpoint: bool = True) -> RationalTape:
    """A small exact grid band, useful for exhaustive branch tests.

    With ``midpoint=True`` (default) values are ``(2k+1)/(2D)`` for
    ``k = 0..D-1`` (midpoints of the ``D`` equal cells).  With
    ``midpoint=False`` values are ``k/D`` for ``k = 0..D-1``.
    """
    d = int(denominator)
    if d < 1:
        raise TapeError("grid denominator must be positive")
    if midpoint:
        values = [Fraction(2 * k + 1, 2 * d) for k in range(d)]
    else:
        values = [Fraction(k, d) for k in range(d)]
    return RationalTape(name, values)
