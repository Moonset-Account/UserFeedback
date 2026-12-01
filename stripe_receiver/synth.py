"""Local synthetic data builders for the receiver model.

Everything here generates in-memory scheduled symbol streams; no network,
files or external data are involved.  The builders let tests express the
boundary and interleaving cases from the task: marker wrap-around, a channel
one beat late, dropped marker rounds, burst overflow and clock drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import ChannelInput, Event, data, idle, marker


def payload(round_no: int, channel_index: int, symbol_index: int = 0, base: int = 100) -> int:
    """Deterministic, globally distinguishable data payload code."""
    return base * round_no + 10 * channel_index + symbol_index


class Scenario:
    """Accumulate per-channel scheduled events and build ``ChannelInput``s."""

    def __init__(self, channels: Sequence[str]):
        self.channels = tuple(channels)
        self._events: dict[str, list[Event]] = {c: [] for c in self.channels}

    def add(self, channel: str, symbol, tick: int) -> "Scenario":
        if channel not in self._events:
            raise KeyError(f"unknown channel {channel!r}; arrangement is {self.channels}")
        self._events[channel].append(Event(symbol, tick))
        return self

    def add_round(
        self,
        channel: str,
        round_no: int,
        *,
        modulus: int,
        marker_tick: int,
        data_payloads: int | Sequence[int],
        idle_len: int = 3,
        idle_group: int = 0,
        extra_idle_groups: Mapping[int, int] | None = None,
        step: int = 1,
    ) -> "Scenario":
        """Append one marker-delimited round.

        Layout (ticks advance by ``step`` per symbol after the marker)::

            Marker(round_no % modulus) at marker_tick
            Data x len(data_payloads)
            Idle(idle_group) x idle_len          # the designated group
            Idle(g) x n for each extra group     # other, non-designated groups
        """
        if isinstance(data_payloads, int):
            payloads = (data_payloads,)
        else:
            payloads = tuple(data_payloads)
        if not payloads:
            raise ValueError("a round must contain at least one data symbol")

        self.add(channel, marker(round_no % modulus), marker_tick)
        for k, value in enumerate(payloads):
            self.add(channel, data(value), marker_tick + (1 + k) * step)

        offset = 1 + len(payloads)
        for k in range(idle_len):
            self.add(channel, idle(idle_group), marker_tick + (offset + k) * step)

        if extra_idle_groups:
            cursor = offset + idle_len
            for group, count in extra_idle_groups.items():
                for k in range(count):
                    self.add(channel, idle(group), marker_tick + (cursor + k) * step)
                cursor += count
        return self

    def burst(self, channel: str, tick: int, symbols: Sequence) -> "Scenario":
        """Inject several symbols at the same tick (a clock burst)."""
        for sym in symbols:
            self.add(channel, sym, tick)
        return self

    def channel_inputs(self) -> dict[str, ChannelInput]:
        return {c: ChannelInput(c, events) for c, events in self._events.items()}


def uniform_tick(round_no: int, *, period: int, skew: int = 0) -> int:
    """Marker arrival tick for a uniformly spaced channel."""
    return round_no * period + skew


def standard_stripe_scenario(
    channels: Sequence[str],
    *,
    rounds: Sequence[int] = (0, 1, 2, 3),
    modulus: int = 8,
    period: int = 8,
    skews: Mapping[str, int] | None = None,
    idle_len: int = 3,
    data_per_stripe: int = 1,
    extra_idle_groups: Mapping[int, int] | None = None,
    dropped: Mapping[str, Sequence[int]] | None = None,
    periods: Mapping[str, int] | None = None,
) -> Scenario:
    """Build a well-formed striped scenario with optional perturbations.

    Parameters
    ----------
    skews:
        Per-channel constant arrival offset in ticks (lane skew).
    dropped:
        Mapping channel -> round numbers whose marker (and whole round) is
        omitted, modelling a lost marker.
    periods:
        Per-channel marker period in ticks (clock drift); defaults to
        ``period`` for every channel.
    """
    skews = skews or {}
    dropped = dropped or {}
    periods = periods or {}
    scenario = Scenario(channels)
    index = {c: i for i, c in enumerate(channels)}

    for ch in channels:
        ch_skew = skews.get(ch, 0)
        ch_period = periods.get(ch, period)
        ch_dropped = set(dropped.get(ch, ()))
        for r in rounds:
            if r in ch_dropped:
                continue
            marker_tick = r * ch_period + ch_skew
            if data_per_stripe == 1:
                payloads = payload(r, index[ch])
            else:
                payloads = [
                    payload(r, index[ch], symbol_index=k)
                    for k in range(data_per_stripe)
                ]
            scenario.add_round(
                ch,
                r,
                modulus=modulus,
                marker_tick=marker_tick,
                data_payloads=payloads,
                idle_len=idle_len,
                extra_idle_groups=extra_idle_groups,
            )
    return scenario
