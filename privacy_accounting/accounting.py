"""Exact probability accounting for a batched, masked, stop-decided report channel.

Plain-language model
--------------------
A device carries one Boolean attribute.  The analyst compares two original
values, ``a`` and ``b`` (by default ``False`` and ``True``).  Reporting happens
through three layers:

1. **Batch memory (the masked mapping).**  A batch draws one random permutation
   from value bit (``False -> 0``, ``True -> 1``) to report symbol, remembers it
   for every send in that batch, and never reveals it.  ``MappingPrior.direct``
   is the exact probability of the permutation ``(0, 1)`` (value ``False``
   reports ``0``, value ``True`` reports ``1``); the permutation ``(1, 0)``
   takes the remaining probability.  Every visible probability is an exact sum
   over the reachable hidden mappings.
2. **Per-send perturbation.**  One send emits ``mapping(value) XOR e`` where
   ``e = 0`` with probability ``1 - flip`` and ``e = 1`` with probability
   ``flip``.  ``flip`` is an exact fraction shared by all sends.
3. **Sampling rule.**  After a public answer the device continues with
   probability ``continue_after_zero`` (answer ``0``) or ``continue_after_one``
   (answer ``1``), otherwise it stops.  The default keeps polling while the
   answer is ``0`` and stops on a ``1``.  Reaching ``MAX_SAMPLES`` reports also
   ends the record.  The stop is a visible result: a well-formed record whose
   stop the rule forbids has probability exactly zero.

A visible record is the sequence of report symbols followed by :data:`STOP`.
Structural mistakes (missing/duplicated stop, an over-long record, a symbol
outside ``{0, 1}``) raise :class:`ValueError`; a structurally valid record that
cannot occur has probability ``0``.

A reset clears the remembered mapping of the one named batch and nothing else.
:func:`ledger_probability` accounts for a stream of ``Send``/:class:`Reset`
events across several named batches; a batch's consecutive sends before a reset
share one hidden mapping (that dependency is what makes the reuse check
meaningful), and its sends after a reset share a freshly drawn mapping.

All arithmetic is exact :class:`fractions.Fraction`; floating point is rejected
for every probability input.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Sequence

#: The visible marker that reporting ended.
STOP = "STOP"
#: At most this many reports are sampled inside one visible record.
MAX_SAMPLES = 10
#: The permutation ``a -> 0, b -> 1``.
DIRECT = (0, 1)
#: The permutation ``a -> 1, b -> 0``.
SWAPPED = (1, 0)
#: Both permutations, direct first.
MAPPINGS = (DIRECT, SWAPPED)


def _as_fraction(value: object, name: str) -> Fraction:
    """Return ``value`` as an exact Fraction, rejecting bools and floats."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a probability, not a bool")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, str):
        return Fraction(value)
    if isinstance(value, float):
        raise TypeError(f"{name} must be an exact Fraction, not float")
    raise TypeError(f"{name} must be a Fraction")


def check_probability(value: object, name: str) -> Fraction:
    """Return ``value`` as an exact Fraction in ``[0, 1]`` or raise."""
    result = _as_fraction(value, name)
    if not (0 <= result <= 1):
        raise ValueError(f"{name} must lie in [0, 1]")
    return result


def _as_bool(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise TypeError(f"{name} must be a boolean (or 0/1)")


@dataclass(frozen=True)
class Hypotheses:
    """The two original values being compared.

    The likelihood ratio is always reported as ``P(record | second) / P(record |
    first)``.
    """

    first: bool = False
    second: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "first", _as_bool(self.first, "first"))
        object.__setattr__(self, "second", _as_bool(self.second, "second"))
        if self.first == self.second:
            raise ValueError("the two compared original values must differ")

    def index(self, value: object) -> int:
        """Return ``0`` for the first value, ``1`` for the second."""
        if isinstance(value, bool):
            bit = value
        elif isinstance(value, int) and value in (0, 1):
            bit = bool(value)
        else:
            raise ValueError(f"value {value!r} is not one of the compared hypotheses")
        if bit == self.first:
            return 0
        if bit == self.second:
            return 1
        raise ValueError(f"value {value!r} is not one of the compared hypotheses")

    def value_at(self, index: int) -> bool:
        return self.first if index == 0 else self.second


@dataclass(frozen=True)
class MappingPrior:
    """Exact prior over the two remembered permutations.

    A permutation is indexed by the *actual value bit* (``False -> 0``,
    ``True -> 1``), so it means the same thing regardless of which hypothesis is
    named first.  ``DIRECT = (0, 1)`` maps ``False -> 0, True -> 1`` and has
    probability ``direct``; ``SWAPPED`` takes ``1 - direct``.
    """

    direct: Fraction = Fraction(1, 2)

    def __post_init__(self) -> None:
        object.__setattr__(self, "direct", check_probability(self.direct, "direct"))

    def probability(self, mapping: Sequence[int]) -> Fraction:
        if tuple(mapping) == DIRECT:
            return self.direct
        if tuple(mapping) == SWAPPED:
            return 1 - self.direct
        raise ValueError(f"unknown mapping: {tuple(mapping)!r}")


@dataclass(frozen=True)
class SamplingRule:
    """Continue/stop decision keyed only on the previous public answer.

    After a report showing ``0`` the device draws again with probability
    ``continue_after_zero``; after ``1`` it draws again with probability
    ``continue_after_one``.  Otherwise it stops and the stop is visible.

    The default is the deterministic rule "keep polling while the answer is
    ``0``, stop on a ``1``" (``continue_after_zero=1``,
    ``continue_after_one=0``), which matches "decide from the previous public
    answer" and keeps short records reachable.  Set both to ``1`` to sample the
    full budget, or use other fractions for randomised continuation.
    """

    continue_after_zero: Fraction = Fraction(1)
    continue_after_one: Fraction = Fraction(0)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "continue_after_zero",
            check_probability(self.continue_after_zero, "continue_after_zero"),
        )
        object.__setattr__(
            self,
            "continue_after_one",
            check_probability(self.continue_after_one, "continue_after_one"),
        )

    def continue_probability(self, answer: int) -> Fraction:
        if answer == 0:
            return self.continue_after_zero
        if answer == 1:
            return self.continue_after_one
        raise ValueError("answer must be 0 or 1")

    def stop_probability(self, answer: int) -> Fraction:
        return 1 - self.continue_probability(answer)


@dataclass(frozen=True)
class Protocol:
    """Full single-batch channel: hypotheses, mapping prior, flip, sampling rule."""

    prior: MappingPrior = MappingPrior()
    flip: Fraction = Fraction(0)
    rule: SamplingRule = SamplingRule()
    hypotheses: Hypotheses = Hypotheses()

    def __post_init__(self) -> None:
        if not isinstance(self.prior, MappingPrior):
            raise TypeError("prior must be a MappingPrior")
        if not isinstance(self.rule, SamplingRule):
            raise TypeError("rule must be a SamplingRule")
        if not isinstance(self.hypotheses, Hypotheses):
            raise TypeError("hypotheses must be a Hypotheses")
        object.__setattr__(self, "flip", check_probability(self.flip, "flip"))

    def send_probability(self, value: bool, mapping: Sequence[int], symbol: int) -> Fraction:
        """P(public ``symbol`` | original ``value``, remembered ``mapping``)."""
        base = mapping[1 if value else 0]
        return (1 - self.flip) if symbol == base else self.flip


@dataclass(frozen=True)
class ReportSpec:
    """A structurally valid visible record: reports followed by ``STOP``."""

    record: tuple[object, ...]

    @classmethod
    def parse(cls, items: Iterable[object]) -> "ReportSpec":
        record = tuple(items)
        if not record:
            raise ValueError("a visible record cannot be empty")
        if record[-1] != STOP:
            raise ValueError("a visible record must end with the stop marker")
        if any(item == STOP for item in record[:-1]):
            raise ValueError("the stop marker may appear only once, at the end")
        for item in record[:-1]:
            if isinstance(item, bool) or item not in (0, 1):
                raise ValueError(f"report symbols must be the integers 0 or 1, got {item!r}")
        if len(record) - 1 < 1:
            raise ValueError("a visible record must contain at least one report")
        if len(record) - 1 > MAX_SAMPLES:
            raise ValueError(f"a visible record holds at most {MAX_SAMPLES} reports")
        return cls(record)

    @property
    def symbols(self) -> tuple[int, ...]:
        return tuple(int(item) for item in self.record[:-1])


def _continuation_factor(rule: SamplingRule, symbols: Sequence[int]) -> Fraction:
    """Probability of continuing after each of the first ``n - 1`` answers."""
    factor = Fraction(1)
    for answer in symbols[:-1]:
        factor *= rule.continue_probability(answer)
    return factor


def _stop_factor(rule: SamplingRule, symbols: Sequence[int]) -> Fraction:
    """Probability the record ends after its final answer.

    A record that reaches ``MAX_SAMPLES`` ends for sure; shorter records end when
    the rule stops, with probability ``1 - continue_probability(last answer)``.
    """
    if len(symbols) >= MAX_SAMPLES:
        return Fraction(1)
    return rule.stop_probability(symbols[-1])


def record_symbols_probability(
    symbols: Sequence[int],
    value: bool,
    prior: MappingPrior,
    flip: Fraction,
) -> Fraction:
    """Exact P(symbols | value), summing over the hidden remembered mapping."""
    slot = 1 if value else 0
    total = Fraction(0)
    for mapping in MAPPINGS:
        weight = prior.probability(mapping)
        for symbol in symbols:
            weight *= (1 - flip) if symbol == mapping[slot] else flip
        total += weight
    return total


def visible_probability(record: Iterable[object], value: object, protocol: Protocol) -> Fraction:
    """Exact probability of a visible record under one original value.

    The hidden mapping is marginalised out and the sampling rule acts on public
    answers only.  Raises :class:`ValueError` for a structurally invalid record;
    returns ``Fraction(0)`` for a valid record the channel cannot produce.
    """
    spec = ReportSpec.parse(record)
    # The mapping is indexed by the actual value bit, not by hypothesis order.
    bit = protocol.hypotheses.value_at(protocol.hypotheses.index(value))
    symbols = spec.symbols
    stop = _stop_factor(protocol.rule, symbols)
    if stop == 0:
        return Fraction(0)
    body = record_symbols_probability(symbols, bit, protocol.prior, protocol.flip)
    return _continuation_factor(protocol.rule, symbols) * stop * body


class UnreachableRecord(ValueError):
    """Raised when a visible record has probability zero under both values."""

    def __init__(self, record: Sequence[object]) -> None:
        self.record = tuple(record)
        super().__init__(f"record is unreachable under both compared values: {self.record!r}")


class UndefinedRatio(ArithmeticError):
    """Raised when exactly one side of a likelihood ratio is zero."""

    def __init__(
        self,
        record: Sequence[object],
        *,
        zero_side: str,
        nonzero_value: Fraction,
    ) -> None:
        self.record = tuple(record)
        self.zero_side = zero_side
        self.nonzero_value = nonzero_value
        super().__init__(
            f"likelihood ratio is {'infinite' if zero_side == 'first' else 'zero'}: "
            f"the {'first' if zero_side == 'first' else 'second'} value has probability zero"
        )

    @property
    def direction(self) -> str:
        return "second_over_first" if self.zero_side == "first" else "first_over_second"


def likelihood_ratio(record: Iterable[object], protocol: Protocol) -> Fraction:
    """Exact ``P(record | second) / P(record | first)``.

    Raises :class:`UnreachableRecord` when both sides are zero and
    :class:`UndefinedRatio` when exactly one side is zero, so callers can tell
    the two situations apart.
    """
    items = tuple(record)
    p_first = visible_probability(items, protocol.hypotheses.first, protocol)
    p_second = visible_probability(items, protocol.hypotheses.second, protocol)
    if p_first == 0 and p_second == 0:
        raise UnreachableRecord(items)
    if p_first == 0:
        raise UndefinedRatio(items, zero_side="first", nonzero_value=p_second)
    if p_second == 0:
        raise UndefinedRatio(items, zero_side="second", nonzero_value=p_first)
    return p_second / p_first


def classify_visible(record: Iterable[object], protocol: Protocol) -> dict[str, object]:
    """Classify a visible record against both compared values.

    ``kind`` is ``"reachable"`` (positive on both sides), ``"one_side_zero"``
    (positive on exactly one side), or ``"unreachable"`` (zero on both).  The
    distinction matters: a one-side-zero record is infinitely informative in one
    direction, while an unreachable record is informative in neither.
    """
    items = tuple(record)
    p_first = visible_probability(items, protocol.hypotheses.first, protocol)
    p_second = visible_probability(items, protocol.hypotheses.second, protocol)
    if p_first > 0 and p_second > 0:
        kind = "reachable"
        ratio: Fraction | None = p_second / p_first
    elif p_first > 0 or p_second > 0:
        kind = "one_side_zero"
        ratio = None
    else:
        kind = "unreachable"
        ratio = None
    return {
        "record": items,
        "p_first": p_first,
        "p_second": p_second,
        "kind": kind,
        "likelihood_ratio": ratio,
    }


def visible_records(protocol: Protocol) -> tuple[tuple[object, ...], ...]:
    """Every visible record of one to :data:`MAX_SAMPLES` reports, in order."""
    records: list[tuple[object, ...]] = []
    for length in range(1, MAX_SAMPLES + 1):
        for bits in itertools.product((0, 1), repeat=length):
            records.append(bits + (STOP,))
    return tuple(records)


def enumerate_hidden_states(
    symbols: Sequence[int], value: object, protocol: Protocol
) -> dict[str, object]:
    """Cross-check one reused internal choice by enumerating hidden states.

    Every send of a batch reuses the same remembered mapping, so the sends are
    correlated.  The hidden state is the mapping draw together with the flip coin
    of each send; there are ``2 * 2 ** len(symbols)`` such states.  Summing the
    prior-weighted states that reproduce ``symbols`` must equal the analytic
    marginal produced by :func:`record_symbols_probability`.
    """
    bit = protocol.hypotheses.value_at(protocol.hypotheses.index(value))
    slot = 1 if bit else 0
    analytic = record_symbols_probability(symbols, bit, protocol.prior, protocol.flip)
    total = Fraction(0)
    for mapping in MAPPINGS:
        prior_weight = protocol.prior.probability(mapping)
        for flips in itertools.product((0, 1), repeat=len(symbols)):
            weight = prior_weight
            consistent = True
            for symbol, flip_bit in zip(symbols, flips):
                emitted = mapping[slot] ^ flip_bit
                weight *= protocol.flip if flip_bit else (1 - protocol.flip)
                if emitted != symbol:
                    consistent = False
                    break
            if consistent:
                total += weight
    return {
        "analytic": analytic,
        "enumerated": total,
        "consistent": analytic == total,
        "states": 2 * 2 ** len(symbols),
    }


def reuse_three_check(
    symbols: Sequence[int], value: object, protocol: Protocol
) -> dict[str, object]:
    """The reused-three-times check for exactly three sends of one batch."""
    if len(symbols) != 3:
        raise ValueError("reuse_three_check expects exactly three report symbols")
    result = enumerate_hidden_states(symbols, value, protocol)
    result["symbols"] = tuple(symbols)
    result["value"] = protocol.hypotheses.value_at(protocol.hypotheses.index(value))
    return result


@dataclass(frozen=True)
class _Best:
    ratio: Fraction | None  # None means infinite
    record: tuple[object, ...]
    numerator: Fraction
    denominator: Fraction

    def better_than(self, other: "_Best | None") -> bool:
        if other is None:
            return True
        if self.ratio is None:
            return other.ratio is not None
        if other.ratio is None:
            return False
        return self.ratio > other.ratio


def max_likelihood_ratio(protocol: Protocol) -> dict[str, object]:
    """Scan every visible record of at most :data:`MAX_SAMPLES` reports.

    Returns the strongest ratio in each of the two directions together with the
    record that attains it, plus the records that are zero on exactly one side
    and the records that are unreachable under both values.  An infinite ratio is
    reported with ``"infinite": True`` and ``"ratio": None``.  Ties keep the
    first record in enumeration order (shorter first, then lexicographic).
    """
    best_second: _Best | None = None
    best_first: _Best | None = None
    one_side_zero: list[tuple[object, ...]] = []
    both_unreachable: list[tuple[object, ...]] = []

    for record in visible_records(protocol):
        p_first = visible_probability(record, protocol.hypotheses.first, protocol)
        p_second = visible_probability(record, protocol.hypotheses.second, protocol)
        if p_first == 0 and p_second == 0:
            both_unreachable.append(record)
            continue
        if p_first == 0 or p_second == 0:
            one_side_zero.append(record)

        if p_first == 0:
            candidate = _Best(None, record, p_second, p_first)
        else:
            candidate = _Best(p_second / p_first, record, p_second, p_first)
        if candidate.better_than(best_second):
            best_second = candidate

        if p_second == 0:
            candidate = _Best(None, record, p_first, p_second)
        else:
            candidate = _Best(p_first / p_second, record, p_first, p_second)
        if candidate.better_than(best_first):
            best_first = candidate

    def _render(best: _Best | None) -> dict[str, object] | None:
        if best is None:
            return None
        return {
            "ratio": best.ratio,
            "infinite": best.ratio is None,
            "record": best.record,
            "numerator": best.numerator,
            "denominator": best.denominator,
        }

    return {
        "second_over_first": _render(best_second),
        "first_over_second": _render(best_first),
        "one_side_zero": tuple(one_side_zero),
        "both_unreachable": tuple(both_unreachable),
    }


# ---------------------------------------------------------------------------
# Multi-batch ledger: reset clears one named batch and nothing else.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Send:
    """One send of a public symbol through the named batch."""

    batch: str
    symbol: int

    def __post_init__(self) -> None:
        if not isinstance(self.batch, str) or not self.batch:
            raise ValueError("batch name must be a non-empty string")
        if isinstance(self.symbol, bool) or self.symbol not in (0, 1):
            raise ValueError("a send symbol must be the integer 0 or 1")


@dataclass(frozen=True)
class Reset:
    """Clear the remembered mapping of exactly one named batch."""

    batch: str

    def __post_init__(self) -> None:
        if not isinstance(self.batch, str) or not self.batch:
            raise ValueError("batch name must be a non-empty string")


def _segment_probability(
    symbols: Sequence[int],
    value: bool,
    mapping: Sequence[int] | None,
    protocol: Protocol,
) -> Fraction:
    if not symbols:
        return Fraction(1)
    if mapping is not None:
        weight = Fraction(1)
        for symbol in symbols:
            weight *= protocol.send_probability(value, mapping, symbol)
        return weight
    return record_symbols_probability(symbols, value, protocol.prior, protocol.flip)


def ledger_probability(
    events: Sequence[Send | Reset],
    value: object,
    protocol: Protocol,
    initial: dict[str, Sequence[int] | None] | None = None,
) -> Fraction:
    """Exact probability of a cross-batch send stream under one value.

    ``initial`` maps a batch name to an already remembered mapping (or ``None``
    for "not yet drawn").  Each maximal run of sends in a batch between resets
    reuses one hidden mapping, marginalised over the prior; a :class:`Reset`
    closes that run and the next send of the batch starts a fresh draw.  A reset
    names exactly one batch, so every other batch keeps its mapping and its
    correlation structure.
    """
    bit = protocol.hypotheses.value_at(protocol.hypotheses.index(value))
    state: dict[str, Sequence[int] | None] = {}
    if initial:
        for batch, mapping in initial.items():
            if mapping is not None and tuple(mapping) not in MAPPINGS:
                raise ValueError(f"initial mapping for {batch!r} must be DIRECT, SWAPPED or None")
            state[batch] = None if mapping is None else tuple(mapping)
    open_symbols: dict[str, list[int]] = {}
    total = Fraction(1)

    def close(batch: str) -> None:
        nonlocal total
        symbols = open_symbols.pop(batch, [])
        mapping = state.get(batch)
        total *= _segment_probability(symbols, bit, mapping, protocol)
        state[batch] = mapping

    for event in events:
        if isinstance(event, Send):
            open_symbols.setdefault(event.batch, []).append(event.symbol)
        elif isinstance(event, Reset):
            close(event.batch)
            state[event.batch] = None
        else:
            raise TypeError(f"unknown ledger event: {event!r}")
    for batch in list(open_symbols):
        close(batch)
    return total
