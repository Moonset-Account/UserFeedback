"""Exact Bayesian evidence for a shared recording source.

The module models a segmented recording as follows.

* Candidate sources ``s`` have prior probabilities ``pi_s``.  An "unknown"
  source is simply another candidate with its own prior and observation
  tables.
* A device is powered on once per *session*.  Each power-on draws one gear
  level ``g`` from a prior (uniform by default), and the whole session shares
  that level.  Levels are latent unless a device record fixes them.
* Given source ``s`` and level ``g``, each possible observation symbol has an
  exact probability ``P(o | s, g)``.

Two hypotheses are compared:

``H_shared``
    one source is drawn once and supplies every specified segment;

``H_independent``
    every specified segment draws its source independently, while the gear
    remains shared inside each power-on session.

The evidence of each hypothesis is its marginal likelihood, and the ratio is
the Bayes factor.  All arithmetic uses :class:`fractions.Fraction`; no
floating-point rounding occurs in the evidence values.

Missing readings are marginalized by summing over the possible symbols.  A
missing reading (``None``) means "any symbol"; a partial reading is a set of
symbols that remain possible.  Because a source/gear row is a probability
distribution over the symbol universe, a fully missing reading contributes the
factor 1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional, Sequence, Union

__all__ = [
    "EvidenceModel",
    "EvidenceResult",
    "ForensicOriginError",
    "Segment",
    "Source",
    "ValidationError",
    "ZeroEvidenceError",
    "compute_evidence",
]

Observation = Optional[Union[str, frozenset[str], set[str], list[str], tuple[str, ...]]]


class ForensicOriginError(ValueError):
    """Base class for errors raised by this module."""


class ValidationError(ForensicOriginError):
    """Raised when model inputs are malformed or inconsistent."""


class ZeroEvidenceError(ForensicOriginError):
    """Raised when the evidence ratio is undefined because H_independent is 0."""


# ---------------------------------------------------------------------------
# Exact numeric input conversion
# ---------------------------------------------------------------------------


def _ratio(value: Any, what: str) -> Fraction:
    """Convert ``value`` to an exact non-negative Fraction.

    ``int``, :class:`Fraction`, :class:`Decimal` and rational strings are
    converted exactly.  A ``float`` is converted through its shortest decimal
    representation (``str(value)``) so that values supplied as ``0.1`` mean
    exactly ``1/10``.  This also lets probabilities such as 0.1, 0.2 and 0.7
    sum to exactly one when supplied separately.
    """

    if isinstance(value, bool):
        raise ValidationError(f"{what}: booleans are not valid probabilities")
    if isinstance(value, Fraction):
        result = value
    elif isinstance(value, int):
        result = Fraction(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValidationError(f"{what}: empty rational string")
        try:
            result = Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValidationError(
                f"{what}: {value!r} is not a valid rational number"
            ) from exc
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise ValidationError(f"{what}: probability must be finite")
        result = Fraction(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError(f"{what}: probability must be finite")
        result = Fraction(str(value))
    else:
        raise ValidationError(
            f"{what}: unsupported probability type {type(value).__name__}"
        )
    if result < 0:
        raise ValidationError(f"{what}: probability must be non-negative, got {result}")
    return result


# ---------------------------------------------------------------------------
# Input data objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True, init=False)
class Source:
    """A candidate source with a prior and a probability table per gear.

    Parameters
    ----------
    name:
        Unique source name.  The name ``"unknown"`` is not special: an
        explicit unknown origin is modelled like any other candidate.
    prior:
        Exact prior probability.
    tables:
        Mapping ``gear -> {symbol: probability}``.  Every row is a probability
        distribution over the symbols it lists and must sum to exactly one.
    """

    name: str
    prior: Fraction
    tables: Mapping[str, Mapping[str, Fraction]]

    def __init__(
        self,
        name: str,
        prior: Any,
        tables: Mapping[str, Mapping[str, Any]],
    ) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("source name must be a non-empty string")
        if not isinstance(tables, Mapping) or not tables:
            raise ValidationError(f"source {name!r}: tables must be a non-empty mapping")

        converted_tables: dict[str, Mapping[str, Fraction]] = {}
        for gear, row in tables.items():
            if not isinstance(gear, str) or not gear.strip():
                raise ValidationError(
                    f"source {name!r}: gear names must be non-empty strings"
                )
            if not isinstance(row, Mapping):
                raise ValidationError(
                    f"source {name!r}, gear {gear!r}: row must be a mapping"
                )
            if not row:
                raise ValidationError(
                    f"source {name!r}, gear {gear!r}: row must list at least one symbol"
                )
            converted_row: dict[str, Fraction] = {}
            for symbol, probability in row.items():
                if not isinstance(symbol, str) or not symbol:
                    raise ValidationError(
                        f"source {name!r}, gear {gear!r}: symbols must be non-empty strings"
                    )
                converted_row[symbol] = _ratio(
                    probability,
                    f"source {name!r}, gear {gear!r}, symbol {symbol!r}",
                )
            total = sum(converted_row.values(), Fraction(0))
            if total != 1:
                raise ValidationError(
                    f"source {name!r}, gear {gear!r}: probabilities must sum "
                    f"to exactly 1, got {total}"
                )
            converted_tables[gear] = MappingProxyType(converted_row)

        object.__setattr__(self, "name", name)
        object.__setattr__(self, "prior", _ratio(prior, f"source {name!r} prior"))
        object.__setattr__(self, "tables", MappingProxyType(converted_tables))


@dataclass(frozen=True)
class Segment:
    """A specified recording segment.

    ``session_id`` identifies the power-on that produced the segment; segments
    sharing a session share one gear level.  ``observation`` is the exact
    symbol, ``None`` for a missing reading, or a set of symbols that remain
    possible for a partial reading.
    """

    segment_id: str
    session_id: str
    observation: Observation = None

    def __post_init__(self) -> None:
        if not isinstance(self.segment_id, str) or not self.segment_id.strip():
            raise ValidationError("segment_id must be a non-empty string")
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValidationError("session_id must be a non-empty string")


# ---------------------------------------------------------------------------
# Result object
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceResult:
    """Exact evidence probabilities and their Bayes factor."""

    shared: Fraction
    independent: Fraction
    ratio: Fraction

    @property
    def favors_shared(self) -> bool:
        """True when the shared-source model is better supported."""

        return self.ratio > 1

    def as_dict(self) -> dict[str, Fraction]:
        return {
            "shared": self.shared,
            "independent": self.independent,
            "ratio": self.ratio,
        }

    def describe(self, places: int = 6) -> str:
        """Human-readable summary; the fractions themselves are exact."""

        shared_dec = _decimal_text(self.shared, places)
        independent_dec = _decimal_text(self.independent, places)
        ratio_dec = _decimal_text(self.ratio, places)
        return (
            f"shared={self.shared} ({shared_dec}), "
            f"independent={self.independent} ({independent_dec}), "
            f"ratio={self.ratio} ({ratio_dec})"
        )


def _decimal_text(value: Fraction, places: int) -> str:
    if not isinstance(places, int) or places < 0:
        raise ValueError("places must be a non-negative integer")
    with localcontext() as ctx:
        ctx.prec = places + 12
        decimal_value = Decimal(value.numerator) / Decimal(value.denominator)
        quantum = Decimal(1).scaleb(-places)
        return str(decimal_value.quantize(quantum))


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


def _normalize_observation(
    observation: Observation,
    symbols: frozenset[str],
    label: str,
) -> Observation:
    if observation is None:
        return None
    if isinstance(observation, str):
        if not observation:
            raise ValidationError(f"{label}: observation symbol must not be empty")
        if observation not in symbols:
            raise ValidationError(
                f"{label}: observation symbol {observation!r} does not occur "
                "in any source table"
            )
        return observation
    if isinstance(observation, (set, frozenset, list, tuple)):
        values = list(observation)
        if not values:
            raise ValidationError(
                f"{label}: a partial observation must list at least one possible symbol"
            )
        possible: set[str] = set()
        for symbol in values:
            if not isinstance(symbol, str) or not symbol:
                raise ValidationError(
                    f"{label}: possible symbols must be non-empty strings"
                )
            if symbol not in symbols:
                raise ValidationError(
                    f"{label}: possible symbol {symbol!r} does not occur in any "
                    "source table"
                )
            possible.add(symbol)
        return frozenset(possible)
    raise ValidationError(
        f"{label}: observation must be a symbol, None (missing), or a "
        f"collection of possible symbols, got {type(observation).__name__}"
    )


class EvidenceModel:
    """Compare shared-origin and independent-origin hypotheses exactly.

    Parameters
    ----------
    sources:
        Iterable of :class:`Source` objects with unique names.  Their priors
        must sum to exactly one.
    segments:
        Iterable of :class:`Segment` objects with unique segment ids.
    gear_prior:
        Optional mapping ``gear -> prior probability``.  Keys must match the
        gears used by every source table and probabilities must sum to one.
        Defaults to a uniform distribution over the gears.
    gear_records:
        Optional mapping ``session_id -> gear`` for power-ons whose level is
        known from a device record.  Sessions absent from the mapping use the
        (possibly uniform) ``gear_prior``.  Keys must be known sessions and
        values must be known gears.

    Notes
    -----
    The source table must contain the same gear set for every source, so that
    likelihoods are comparable across sources.  Symbols may be absent from
    particular source rows; an absent symbol has probability zero.
    """

    def __init__(
        self,
        sources: Iterable[Source],
        segments: Iterable[Segment],
        gear_prior: Optional[Mapping[str, Any]] = None,
        gear_records: Optional[Mapping[str, str]] = None,
    ) -> None:
        source_list = list(sources)
        if not source_list:
            raise ValidationError("at least one candidate source is required")
        by_name: dict[str, Source] = {}
        for source in source_list:
            if not isinstance(source, Source):
                raise ValidationError(
                    "sources must be Source instances, got "
                    f"{type(source).__name__}"
                )
            if source.name in by_name:
                raise ValidationError(f"duplicate source name {source.name!r}")
            by_name[source.name] = source

        segment_list = list(segments)
        if not segment_list:
            raise ValidationError("at least one segment is required")
        segment_ids: dict[str, Segment] = {}
        sessions: dict[str, list[str]] = {}
        for segment in segment_list:
            if not isinstance(segment, Segment):
                raise ValidationError(
                    f"segments must be Segment instances, got {type(segment).__name__}"
                )
            if segment.segment_id in segment_ids:
                raise ValidationError(
                    f"duplicate segment id {segment.segment_id!r}"
                )
            segment_ids[segment.segment_id] = segment
            sessions.setdefault(segment.session_id, []).append(segment.segment_id)

        gears: set[str] = set()
        for source in source_list:
            gears.update(source.tables)
        if not gears:
            raise ValidationError("no gear levels are defined")
        for source in source_list:
            missing = gears - set(source.tables)
            if missing:
                raise ValidationError(
                    f"source {source.name!r} has no table for gear(s) "
                    f"{sorted(missing)}; all sources must cover the same gears"
                )

        symbols: set[str] = set()
        for source in source_list:
            for row in source.tables.values():
                symbols.update(row)
        if not symbols:
            raise ValidationError("no observation symbols are defined")
        symbol_set = frozenset(symbols)

        observations: dict[str, Observation] = {}
        for segment in segment_list:
            observations[segment.segment_id] = _normalize_observation(
                segment.observation,
                symbol_set,
                f"segment {segment.segment_id!r}",
            )

        prior_total = sum((source.prior for source in source_list), Fraction(0))
        if prior_total != 1:
            raise ValidationError(
                f"source priors must sum to exactly 1, got {prior_total}"
            )

        gear_list = sorted(gears)
        if gear_prior is None:
            uniform = Fraction(1, len(gear_list))
            converted_prior = {gear: uniform for gear in gear_list}
        else:
            if not isinstance(gear_prior, Mapping):
                raise ValidationError("gear_prior must be a mapping")
            converted_prior = {}
            for gear, probability in gear_prior.items():
                if not isinstance(gear, str) or not gear.strip():
                    raise ValidationError("gear_prior keys must be non-empty strings")
                if gear not in gears:
                    raise ValidationError(
                        f"gear_prior contains unknown gear {gear!r}"
                    )
                converted_prior[gear] = _ratio(
                    probability, f"gear_prior[{gear!r}]"
                )
            missing_gears = gears - set(converted_prior)
            if missing_gears:
                raise ValidationError(
                    f"gear_prior is missing gear(s) {sorted(missing_gears)}"
                )
            total = sum(converted_prior.values(), Fraction(0))
            if total != 1:
                raise ValidationError(
                    f"gear prior probabilities must sum to exactly 1, got {total}"
                )

        records: dict[str, str] = {}
        if gear_records is not None:
            if not isinstance(gear_records, Mapping):
                raise ValidationError("gear_records must be a mapping")
            for session_id, gear in gear_records.items():
                if not isinstance(session_id, str) or not session_id.strip():
                    raise ValidationError(
                        "gear_records keys must be non-empty session ids"
                    )
                if session_id not in sessions:
                    raise ValidationError(
                        f"gear_records refers to unknown session {session_id!r}"
                    )
                if not isinstance(gear, str) or gear not in gears:
                    raise ValidationError(
                        f"gear_records[{session_id!r}] has unknown gear {gear!r}"
                    )
                records[session_id] = gear

        session_weights: dict[str, tuple[tuple[str, Fraction], ...]] = {}
        for session_id in sessions:
            if session_id in records:
                session_weights[session_id] = (
                    (records[session_id], Fraction(1)),
                )
            else:
                session_weights[session_id] = tuple(converted_prior.items())

        self._sources = tuple(source_list)
        self._segments = tuple(segment_list)
        self._sessions = {sid: tuple(ids) for sid, ids in sessions.items()}
        self._observations = observations
        self._symbols = symbol_set
        self._gears = tuple(gear_list)
        self._gear_prior = MappingProxyType(dict(converted_prior))
        self._gear_records = MappingProxyType(dict(records))
        self._session_weights = session_weights

    # -- read-only views -------------------------------------------------

    @property
    def sources(self) -> tuple[Source, ...]:
        return self._sources

    @property
    def segments(self) -> tuple[Segment, ...]:
        return self._segments

    @property
    def sessions(self) -> dict[str, tuple[str, ...]]:
        return dict(self._sessions)

    @property
    def symbols(self) -> frozenset[str]:
        return self._symbols

    @property
    def gears(self) -> tuple[str, ...]:
        return self._gears

    @property
    def gear_prior(self) -> Mapping[str, Fraction]:
        return self._gear_prior

    @property
    def gear_records(self) -> Mapping[str, str]:
        return self._gear_records

    # -- likelihood kernels ----------------------------------------------

    @staticmethod
    def _observation_probability(
        source: Source,
        gear: str,
        observation: Observation,
    ) -> Fraction:
        row = source.tables[gear]
        if observation is None:
            return sum(row.values(), Fraction(0))
        if isinstance(observation, str):
            return row.get(observation, Fraction(0))
        return sum(
            (row.get(symbol, Fraction(0)) for symbol in observation),
            Fraction(0),
        )

    def _shared_session_factor(self, source: Source, session_id: str) -> Fraction:
        """P(observations in session | source), marginalizing the gear."""

        total = Fraction(0)
        for gear, gear_weight in self._session_weights[session_id]:
            term = gear_weight
            for segment_id in self._sessions[session_id]:
                term *= self._observation_probability(
                    source, gear, self._observations[segment_id]
                )
                if term == 0:
                    break
            total += term
        return total

    def _independent_session_factor(self, session_id: str) -> Fraction:
        """P(observations in session | independent sources), marginalizing gear."""

        total = Fraction(0)
        for gear, gear_weight in self._session_weights[session_id]:
            term = gear_weight
            for segment_id in self._sessions[session_id]:
                observation = self._observations[segment_id]
                per_segment = sum(
                    (
                        source.prior
                        * self._observation_probability(source, gear, observation)
                        for source in self._sources
                    ),
                    Fraction(0),
                )
                term *= per_segment
                if term == 0:
                    break
            total += term
        return total

    # -- public computations ---------------------------------------------

    def shared_evidence(self) -> Fraction:
        """Marginal likelihood of the shared-source hypothesis."""

        total = Fraction(0)
        for source in self._sources:
            if source.prior == 0:
                continue
            term = source.prior
            for session_id in self._sessions:
                term *= self._shared_session_factor(source, session_id)
                if term == 0:
                    break
            total += term
        return total

    def independent_evidence(self) -> Fraction:
        """Marginal likelihood of the independent-source hypothesis."""

        total = Fraction(1)
        for session_id in self._sessions:
            total *= self._independent_session_factor(session_id)
            if total == 0:
                break
        return total

    def result(self) -> EvidenceResult:
        """Return both evidence probabilities and the exact ratio."""

        shared = self.shared_evidence()
        independent = self.independent_evidence()
        if independent == 0:
            raise ZeroEvidenceError(
                "the independent-source hypothesis assigns zero evidence; "
                "the evidence ratio is undefined"
            )
        return EvidenceResult(shared=shared, independent=independent, ratio=shared / independent)

    def bayes_factor(self) -> Fraction:
        """Alias for ``result().ratio``."""

        return self.result().ratio

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(sources={len(self._sources)}, "
            f"segments={len(self._segments)}, sessions={len(self._sessions)}, "
            f"gears={self._gears})"
        )


def compute_evidence(
    sources: Iterable[Source],
    segments: Iterable[Segment],
    *,
    gear_prior: Optional[Mapping[str, Any]] = None,
    gear_records: Optional[Mapping[str, str]] = None,
) -> EvidenceResult:
    """Convenience wrapper returning an :class:`EvidenceResult`."""

    return EvidenceModel(
        sources,
        segments,
        gear_prior=gear_prior,
        gear_records=gear_records,
    ).result()
