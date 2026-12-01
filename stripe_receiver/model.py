"""Domain model for the virtual receive-port stripe receiver.

The module defines the symbols that travel on each physical channel, the
scheduled arrival events (each channel follows its own clock on the global
read tick grid), the receiver configuration and the result records.

The framing convention used by the receiver is documented in README.md and
summarised here::

    Marker(round % modulus) | Data x D | Idle group(s) | Marker(next round)

A *stripe round* is the data belonging to one marker round: every configured
channel contributes ``data_per_stripe`` data symbols, taken in channel
arrangement order when the stripe is interleaved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------------------
# Symbols
# ---------------------------------------------------------------------------


class SymbolKind(str, Enum):
    DATA = "data"
    IDLE = "idle"
    MARKER = "marker"


@dataclass(frozen=True, slots=True)
class Symbol:
    """A symbol on a physical channel stream.

    Use the :func:`data`, :func:`idle` and :func:`marker` constructors rather
    than constructing ``Symbol`` directly.
    """

    kind: SymbolKind
    payload: int = 0
    group: int | None = None
    tag: int | None = None

    def __post_init__(self) -> None:
        if self.kind is SymbolKind.DATA:
            if not isinstance(self.payload, int):
                raise TypeError("data payload must be an int")
        elif self.kind is SymbolKind.IDLE:
            if self.group is None:
                raise ValueError("idle symbol requires a group id")
        elif self.kind is SymbolKind.MARKER:
            if self.tag is None or not isinstance(self.tag, int) or self.tag < 0:
                raise ValueError("marker requires a non-negative rolling tag")


def data(payload: int) -> Symbol:
    """Create a data symbol carrying integer ``payload``."""
    return Symbol(SymbolKind.DATA, payload=payload)


def idle(group: int) -> Symbol:
    """Create an idle symbol belonging to idle ``group``."""
    return Symbol(SymbolKind.IDLE, group=group)


def marker(tag: int) -> Symbol:
    """Create an alignment marker carrying the modulo-``modulus`` tag."""
    return Symbol(SymbolKind.MARKER, tag=tag)


@dataclass(frozen=True, slots=True)
class Event:
    """One symbol delivered by a channel clock at global tick ``tick``."""

    symbol: Symbol
    tick: int

    def __post_init__(self) -> None:
        if not isinstance(self.tick, int) or isinstance(self.tick, bool) or self.tick < 0:
            raise ValueError("event tick must be a non-negative int")


@dataclass(frozen=True, slots=True, init=False)
class ChannelInput:
    """The complete scheduled stream of one physical channel."""

    channel: str
    events: tuple[Event, ...]

    def __init__(self, channel: str, events: Sequence[Event]):
        object.__setattr__(self, "channel", channel)
        ordered = tuple(sorted(events, key=lambda e: (e.tick, 0)))
        object.__setattr__(self, "events", ordered)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReceiverConfig:
    """Configuration of the receive-end model.

    Parameters
    ----------
    channels:
        Ordered physical channel arrangement.  This order is the stripe
        interleaving order and the per-tick read order.
    modulus:
        Fixed modulus of the rolling marker numbers (``tag = round % modulus``).
    marker_period:
        Nominal marker-to-marker interval in global read ticks (``T``).
        The initial-lock skew rule is ``spread < T / 2``, evaluated exactly as
        ``2 * spread < marker_period``.
    buffer_depth:
        Per-channel jitter FIFO capacity in symbols.  An arrival that finds the
        FIFO already full is an overflow.
    read_period / read_phase:
        Receiver read beat.  Reads happen at ticks satisfying
        ``(t - read_phase) % read_period == 0`` with ``t >= read_phase``.
        One symbol is popped from each non-empty channel FIFO per read beat.
    data_per_stripe:
        Number of data symbols each channel contributes to one stripe round.
    compensable_groups:
        Idle group ids inside which drift compensation is allowed to add or
        delete symbols.  Idle symbols of any other group are never touched.
    max_compensation:
        Maximum number of idle symbols added/deleted per channel per round.
    symbol_tick:
        Nominal duration of one channel symbol in global ticks; used to turn
        a measured marker-interval drift into an idle-symbol adjustment.
    marker_timeout:
        Ticks without a marker on a locked channel before a timeout loss is
        declared.  Defaults to ``2 * marker_period``.
    """

    channels: tuple[str, ...]
    modulus: int = 8
    marker_period: int = 16
    buffer_depth: int = 8
    read_period: int = 1
    read_phase: int = 0
    data_per_stripe: int = 1
    compensable_groups: frozenset[int] = field(default_factory=lambda: frozenset({0}))
    max_compensation: int = 2
    symbol_tick: int = 1
    marker_timeout: int | None = None

    def __post_init__(self) -> None:
        if not self.channels or any(not isinstance(c, str) or not c for c in self.channels):
            raise ValueError("channels must be a non-empty sequence of non-empty strings")
        if len(set(self.channels)) != len(self.channels):
            raise ValueError("channel arrangement must not contain duplicates")
        if self.modulus < 2:
            raise ValueError("modulus must be >= 2 so wrapped tags stay unambiguous")
        if self.marker_period < 1:
            raise ValueError("marker_period must be positive")
        if self.buffer_depth < 1:
            raise ValueError("buffer_depth must be positive")
        if self.read_period < 1:
            raise ValueError("read_period must be positive")
        if not (0 <= self.read_phase < self.read_period):
            raise ValueError("read_phase must satisfy 0 <= read_phase < read_period")
        if self.data_per_stripe < 1:
            raise ValueError("data_per_stripe must be positive")
        if self.max_compensation < 0:
            raise ValueError("max_compensation must be non-negative")
        if self.symbol_tick < 1:
            raise ValueError("symbol_tick must be positive")
        if self.marker_timeout is not None and self.marker_timeout < self.marker_period:
            raise ValueError("marker_timeout must be >= marker_period")
        if not isinstance(self.compensable_groups, frozenset):
            object.__setattr__(self, "compensable_groups", frozenset(self.compensable_groups))

    @property
    def timeout(self) -> int:
        return self.marker_timeout if self.marker_timeout is not None else 2 * self.marker_period


# ---------------------------------------------------------------------------
# Output records
# ---------------------------------------------------------------------------


class LossReason(str, Enum):
    MARKER_LOST = "marker_lost"
    BUFFER_OVERFLOW = "buffer_overflow"
    MARKER_TIMEOUT = "marker_timeout"
    INITIAL_ACQUISITION_FAILED = "initial_acquisition_failed"


class LockKind(str, Enum):
    INITIAL = "initial"
    RELOCK = "relock"


@dataclass(frozen=True, slots=True)
class MarkerObs:
    """A marker actually consumed by the receiver."""

    channel: str
    tag: int
    midx: int  # per-channel ordinal of this marker (0-based)
    arrival_tick: int
    consume_tick: int
    round_seq: int | None = None


@dataclass(frozen=True, slots=True)
class RoundMatch:
    """A set of same-round markers, one per channel, passing the skew rule."""

    tag: int
    markers: Mapping[str, MarkerObs]
    spread: int
    first_tick: int
    last_tick: int

    @property
    def key(self) -> tuple[int, tuple[int, ...]]:
        return (self.tag, tuple(self.markers[c].midx for c in self.markers))


@dataclass(frozen=True, slots=True)
class LockEvent:
    tick: int
    kind: str
    round_tag: int
    round_seq: int
    spread: int
    required_consecutive_rounds: int
    marker_ticks: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class LossEvent:
    """First-hand evidence of a loss of lock condition."""

    tick: int  # tick at which the receiver asserted the condition
    occurrence_tick: int  # estimated tick at which the valid framing broke
    channel: str
    reason: str
    detail: str
    expected_tag: int | None = None
    received_tag: int | None = None
    buffer_depth: int | None = None


@dataclass(frozen=True, slots=True)
class CompensationAction:
    """One drift-compensation adjustment, always inside a designated idle group."""

    tick: int
    channel: str
    round_seq: int
    round_tag: int
    group: int
    operation: str  # "add" or "delete"
    count: int
    drift_ticks: int
    reason: str


@dataclass(frozen=True, slots=True)
class ChannelStripeDetail:
    channel: str
    data: tuple[int, ...]
    idle_group_counts: Mapping[int, int]
    marker_arrival_tick: int
    next_marker_arrival_tick: int | None
    marker_interval: int | None
    compensation: tuple[CompensationAction, ...] = ()


@dataclass(frozen=True, slots=True)
class Stripe:
    """One valid data stripe, interleaved in channel arrangement order."""

    index: int
    round_tag: int
    round_seq: int
    order: tuple[str, ...]
    data: Mapping[str, tuple[int, ...]]
    interleaved: tuple[int, ...]
    locked_at_tick: int
    data_ready_tick: int
    spread: int
    marker_arrival_ticks: Mapping[str, int]
    channels: Mapping[str, ChannelStripeDetail]
    compensation: tuple[CompensationAction, ...]


@dataclass(frozen=True, slots=True)
class InvalidInterval:
    """A span that the receiver could not decide as valid stripe output."""

    index: int
    start_tick: int
    end_tick: int | None
    reason: str
    detail: str
    loss: LossEvent | None = None
    relock_tick: int | None = None
    relock_round_tag: int | None = None


@dataclass(frozen=True, slots=True)
class ReceiverStats:
    ticks_simulated: int
    events_seen: int
    symbols_read: int
    empty_read_beats: int
    overflow_events: int
    markers_seen: int


@dataclass(frozen=True, slots=True)
class ReceiverResult:
    stripes: tuple[Stripe, ...]
    interleaved_data: tuple[int, ...]
    invalid_intervals: tuple[InvalidInterval, ...]
    loss_events: tuple[LossEvent, ...]
    first_loss: LossEvent | None
    lock_events: tuple[LockEvent, ...]
    compensation: tuple[CompensationAction, ...]
    stats: ReceiverStats
    horizon: int

    @property
    def locked(self) -> bool:
        return bool(self.lock_events)
