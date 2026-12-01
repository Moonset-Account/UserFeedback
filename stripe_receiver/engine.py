"""Tick-accurate receiver engine.

The engine runs a global read tick grid.  At every tick it:

1. delivers scheduled channel symbols into per-channel depth-limited FIFO
   buffers (overflow is a loss-of-lock condition);
2. at the receiver read beat pops one symbol per channel and feeds the
   per-channel framing parser;
3. correlates rolling marker tags across channels, enforcing the
   ``spread < marker_period / 2`` rule;
4. runs the lock state machine (one common round for initial lock; two
   consecutive common rounds after any loss);
5. emits stripes once every channel has supplied its data symbols for the
   active locked round;
6. evaluates drift compensation on completed designated idle groups.

The implementation is deliberately deterministic and dependency-free so the
behaviour can be asserted with local synthetic data.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping, Sequence

from .model import (
    ChannelInput,
    ChannelStripeDetail,
    CompensationAction,
    Event,
    InvalidInterval,
    LockEvent,
    LockKind,
    LossEvent,
    LossReason,
    MarkerObs,
    ReceiverConfig,
    ReceiverResult,
    ReceiverStats,
    RoundMatch,
    Stripe,
    SymbolKind,
)

PHASE_SEARCH = "search"
PHASE_LOCKED = "locked"


class TagUnwrapper:
    """Reconstruct a monotonic round counter from modulo-``m`` tags."""

    __slots__ = ("modulus", "unwrapped")

    def __init__(self, modulus: int) -> None:
        self.modulus = modulus
        self.unwrapped: int | None = None

    def unwrap(self, tag: int) -> int:
        if self.unwrapped is None:
            self.unwrapped = tag
            return self.unwrapped
        delta = (tag - self.unwrapped) % self.modulus
        if delta == 0:
            delta = self.modulus  # same tag after a full modulus cycle
        self.unwrapped += delta
        return self.unwrapped


def correlate_matches(
    logs: Mapping[str, Sequence[MarkerObs]],
    cfg: ReceiverConfig,
    *,
    enforce_skew: bool = True,
) -> list[RoundMatch]:
    """Pair same-tag markers across channels into common-round candidates.

    The first configured channel anchors the search.  For each of its markers
    the nearest same-tag marker on every other channel is selected (proximity
    plus the sub-half-period window makes wrap duplicates unambiguous).
    """

    order = cfg.channels
    anchor = logs[order[0]]
    matches: list[RoundMatch] = []

    for m0 in anchor:
        chosen: dict[str, MarkerObs] = {order[0]: m0}
        for ch in order[1:]:
            same_tag = [m for m in logs[ch] if m.tag == m0.tag]
            if not same_tag:
                chosen = {}
                break
            chosen[ch] = min(
                same_tag,
                key=lambda m: (abs(m.arrival_tick - m0.arrival_tick), m.arrival_tick),
            )
        if not chosen:
            continue

        arrivals = [m.arrival_tick for m in chosen.values()]
        spread = max(arrivals) - min(arrivals)
        if enforce_skew and 2 * spread >= cfg.marker_period:
            # Strict rule: allowed时差 < half a marker period.
            continue

        matches.append(
            RoundMatch(
                tag=m0.tag,
                markers=chosen,
                spread=spread,
                first_tick=min(arrivals),
                last_tick=max(arrivals),
            )
        )

    return matches


class DriftCompensator:
    """Decide add/delete idle adjustments inside designated idle groups.

    A measured marker interval shorter than the nominal period means the
    channel clock is fast: the receiver deletes idle symbols.  A longer
    interval means a slow channel: the receiver inserts idle symbols into
    the designated group.  Every action is bounded by ``max_compensation``
    and deletion never touches symbols outside ``compensable_groups``.
    """

    def evaluate(
        self,
        *,
        channel: str,
        round_seq: int,
        round_tag: int,
        segment: Sequence,
        interval: int | None,
        decision_tick: int,
        cfg: ReceiverConfig,
    ) -> tuple[CompensationAction, ...]:
        if interval is None:
            return ()

        drift = interval - cfg.marker_period
        if drift == 0:
            return ()

        units = abs(drift) // cfg.symbol_tick
        if units == 0:
            return ()
        units = min(units, cfg.max_compensation)
        if units == 0:
            return ()

        designated = [
            s for s in segment
            if s.kind is SymbolKind.IDLE and s.group in cfg.compensable_groups
        ]
        if not designated:
            # No designated idle group exists in this segment: compensation is
            # not permitted anywhere else.
            return ()

        actions: list[CompensationAction] = []
        if drift < 0:  # fast channel -> delete received idle symbols
            remaining = units
            # Walk the designated groups in stream order and delete from them.
            per_group: dict[int, int] = {}
            for sym in designated:
                if remaining <= 0:
                    break
                used = per_group.get(sym.group, 0)
                group_total = sum(1 for s in designated if s.group == sym.group)
                if used < group_total:
                    per_group[sym.group] = used + 1
                    remaining -= 1
            for group, count in per_group.items():
                actions.append(
                    CompensationAction(
                        tick=decision_tick,
                        channel=channel,
                        round_seq=round_seq,
                        round_tag=round_tag,
                        group=group,
                        operation="delete",
                        count=count,
                        drift_ticks=drift,
                        reason=(
                            f"marker interval {interval} < nominal {cfg.marker_period} "
                            f"(drift {drift} ticks); removed {count} idle symbol(s) "
                            f"from designated group {group}"
                        ),
                    )
                )
        else:  # slow channel -> insert synthetic idle symbols
            group = designated[0].group
            actions.append(
                CompensationAction(
                    tick=decision_tick,
                    channel=channel,
                    round_seq=round_seq,
                    round_tag=round_tag,
                    group=group,
                    operation="add",
                    count=units,
                    drift_ticks=drift,
                    reason=(
                        f"marker interval {interval} > nominal {cfg.marker_period} "
                        f"(drift +{drift} ticks); inserted {units} idle symbol(s) "
                        f"into designated group {group}"
                    ),
                )
            )
        return tuple(actions)


@dataclass
class _ActiveRound:
    match: RoundMatch
    seq: int
    lock_tick: int

    @property
    def tag(self) -> int:
        return self.match.tag


@dataclass
class _StripeDraft:
    index: int
    tag: int
    seq: int
    key: tuple[int, tuple[int, ...]]
    data: Mapping[str, tuple[int, ...]]
    interleaved: tuple[int, ...]
    emit_tick: int
    lock_tick: int
    match: RoundMatch


class _ChannelRuntime:
    __slots__ = (
        "input",
        "by_tick",
        "buf",
        "markers",
        "marker_index",
        "last_marker",
        "cur",
        "segments",
        "empty_reads",
        "reads",
        "arrival_count",
    )

    def __init__(self, channel_input: ChannelInput) -> None:
        self.input = channel_input
        self.by_tick: dict[int, list[Event]] = {}
        for ev in channel_input.events:
            self.by_tick.setdefault(ev.tick, []).append(ev)
        self.buf: list[tuple[object, int]] = []  # (Symbol, arrival_tick); deque not needed at these sizes
        self.markers: list[MarkerObs] = []
        self.marker_index = 0
        self.last_marker: MarkerObs | None = None
        self.cur: list = []
        self.segments: dict[int, list] = {}
        self.empty_reads = 0
        self.reads = 0
        self.arrival_count = len(channel_input.events)


class Receiver:
    """The receive-end model.  Construct with :class:`ReceiverConfig`, call :meth:`run`."""

    def __init__(self, config: ReceiverConfig) -> None:
        self.cfg = config
        self.compensator = DriftCompensator()

    # ------------------------------------------------------------------ run
    def run(
        self,
        streams: Mapping[str, ChannelInput],
        horizon: int | None = None,
    ) -> ReceiverResult:
        cfg = self.cfg
        order = cfg.channels

        missing = [c for c in order if c not in streams]
        if missing:
            raise ValueError(f"missing channel inputs for arrangement: {missing}")
        extra = [c for c in streams if c not in order]
        if extra:
            raise ValueError(f"channel inputs not in arrangement: {extra}")

        rt = {c: _ChannelRuntime(streams[c]) for c in order}
        max_tick = max(
            (ev.tick for c in order for ev in rt[c].input.events),
            default=0,
        )
        if horizon is None:
            horizon = max_tick + cfg.read_period
        if horizon < 0:
            raise ValueError("horizon must be non-negative")

        # Per-run state.
        self._rt = rt
        self._phase = PHASE_SEARCH
        self._require_streak = 1
        self._streak = 0
        self._streak_tag: int | None = None
        self._streak_midx: dict[str, int] | None = None
        self._current: _ActiveRound | None = None
        self._accepted: set[tuple[int, tuple[int, ...]]] = set()
        self._unwrap = TagUnwrapper(cfg.modulus)
        self._lock_events: list[LockEvent] = []
        self._loss_events: list[LossEvent] = []
        self._lock_losses: list[LossEvent] = []
        self._intervals: list[InvalidInterval] = []
        self._open_interval_index: int | None = None
        self._drafts: list[_StripeDraft] = []
        self._emitted: set[tuple[int, tuple[int, ...]]] = set()
        self._overflow_count = 0
        self._symbols_read = 0
        self._empty_reads = 0
        self._markers_seen = 0
        self._events_seen = sum(rt[c].arrival_count for c in order)

        for t in range(horizon + 1):
            self._deliver_arrivals(t)
            self._read_beat(t)
            self._watchdog(t)

        self._flush_segments()
        stripes, all_actions = self._build_stripes()
        self._append_initial_failure_if_needed(horizon)

        interleaved = tuple(p for s in stripes for p in s.interleaved)
        stats = ReceiverStats(
            ticks_simulated=horizon + 1,
            events_seen=self._events_seen,
            symbols_read=self._symbols_read,
            empty_read_beats=self._empty_reads,
            overflow_events=self._overflow_count,
            markers_seen=self._markers_seen,
        )
        return ReceiverResult(
            stripes=stripes,
            interleaved_data=interleaved,
            invalid_intervals=tuple(self._intervals),
            loss_events=tuple(self._loss_events),
            first_loss=self._lock_losses[0] if self._lock_losses else None,
            lock_events=tuple(self._lock_events),
            compensation=tuple(all_actions),
            stats=stats,
            horizon=horizon,
        )

    # ------------------------------------------------------------- tick steps
    def _deliver_arrivals(self, t: int) -> None:
        cfg = self.cfg
        for ch in cfg.channels:
            runtime = self._rt[ch]
            for ev in runtime.by_tick.get(t, ()):  # stable order within a tick
                if len(runtime.buf) >= cfg.buffer_depth:
                    self._overflow_count += 1
                    loss = LossEvent(
                        tick=t,
                        occurrence_tick=t,
                        channel=ch,
                        reason=LossReason.BUFFER_OVERFLOW.value,
                        detail=(
                            f"channel {ch!r} FIFO depth {cfg.buffer_depth} full at tick {t}; "
                            f"arriving symbol {ev.symbol.kind.value} dropped"
                        ),
                        buffer_depth=cfg.buffer_depth,
                    )
                    self._record_loss(loss)
                    continue  # overflow: the arriving symbol is rejected
                runtime.buf.append((ev.symbol, ev.tick))

    def _read_beat(self, t: int) -> None:
        cfg = self.cfg
        if t < cfg.read_phase or (t - cfg.read_phase) % cfg.read_period != 0:
            return
        for ch in cfg.channels:
            runtime = self._rt[ch]
            if not runtime.buf:
                runtime.empty_reads += 1
                self._empty_reads += 1
                continue
            symbol, arrival_tick = runtime.buf.pop(0)
            runtime.reads += 1
            self._symbols_read += 1
            self._handle_symbol(ch, runtime, symbol, consume_tick=t, arrival_tick=arrival_tick)

    def _watchdog(self, t: int) -> None:
        if self._phase != PHASE_LOCKED:
            return
        timeout = self.cfg.timeout
        for ch in self.cfg.channels:
            last = self._rt[ch].last_marker
            if last is not None and t - last.consume_tick > timeout:
                loss = LossEvent(
                    tick=t,
                    occurrence_tick=last.arrival_tick + self.cfg.marker_period,
                    channel=ch,
                    reason=LossReason.MARKER_TIMEOUT.value,
                    detail=(
                        f"channel {ch!r} produced no marker for more than {timeout} ticks "
                        f"after marker tag {last.tag} at arrival tick {last.arrival_tick}"
                    ),
                    expected_tag=(last.tag + 1) % self.cfg.modulus,
                    received_tag=None,
                )
                self._record_loss(loss)
                return

    # ---------------------------------------------------------- symbol parse
    def _handle_symbol(self, ch: str, runtime: _ChannelRuntime, symbol, *, consume_tick: int, arrival_tick: int) -> None:
        if symbol.kind is SymbolKind.MARKER:
            self._on_marker(ch, runtime, symbol.tag, consume_tick, arrival_tick)
        else:
            runtime.cur.append(symbol)
        self._maybe_emit_stripe(consume_tick)

    def _on_marker(self, ch: str, runtime: _ChannelRuntime, tag: int, consume_tick: int, arrival_tick: int) -> None:
        cfg = self.cfg
        midx = runtime.marker_index
        obs = MarkerObs(
            channel=ch,
            tag=tag,
            midx=midx,
            arrival_tick=arrival_tick,
            consume_tick=consume_tick,
        )

        if runtime.last_marker is not None:
            # The symbols accumulated since the previous marker form the
            # segment belonging to that previous marker round.
            runtime.segments[runtime.last_marker.midx] = runtime.cur
        runtime.cur = []
        runtime.segments[midx] = runtime.cur

        runtime.markers.append(obs)
        runtime.last_marker = obs
        runtime.marker_index += 1
        self._markers_seen += 1

        # Tag-roll continuity reveals a lost marker round on this channel.
        if len(runtime.markers) >= 2:
            prev = runtime.markers[-2]
            gap_steps = (tag - prev.tag) % cfg.modulus
            if gap_steps == 0:
                gap_steps = cfg.modulus
            missed_rounds = gap_steps - 1
            expected_tag = (prev.tag + 1) % cfg.modulus
            if missed_rounds > 0:
                loss = LossEvent(
                    tick=consume_tick,
                    occurrence_tick=prev.arrival_tick + cfg.marker_period,
                    channel=ch,
                    reason=LossReason.MARKER_LOST.value,
                    detail=(
                        f"channel {ch!r} marker tag sequence {prev.tag} -> {tag} (mod {cfg.modulus}) "
                        f"skips {missed_rounds} round(s); expected next tag {expected_tag}; "
                        f"missing marker due near tick {prev.arrival_tick + cfg.marker_period}"
                    ),
                    expected_tag=expected_tag,
                    received_tag=tag,
                )
                self._record_loss(loss)

        self._advance_matches(consume_tick)

    # ----------------------------------------------------------- loss / lock
    def _record_loss(self, loss: LossEvent) -> None:
        self._loss_events.append(loss)
        if self._phase == PHASE_LOCKED:
            self._lock_losses.append(loss)
            interval = InvalidInterval(
                index=len(self._intervals),
                start_tick=loss.occurrence_tick,
                end_tick=None,
                reason=loss.reason,
                detail=loss.detail,
                loss=loss,
            )
            self._intervals.append(interval)
            self._open_interval_index = len(self._intervals) - 1
            self._phase = PHASE_SEARCH
            self._require_streak = 2
            self._streak = 0
            self._streak_tag = None
            self._streak_midx = None
            self._current = None

    def _advance_matches(self, t: int) -> None:
        logs = {ch: self._rt[ch].markers for ch in self.cfg.channels}
        for match in correlate_matches(logs, self.cfg):
            if match.key in self._accepted:
                continue
            self._accepted.add(match.key)
            seq = self._unwrap.unwrap(match.tag)
            self._on_common_round(match, seq, t)

    def _on_common_round(self, match: RoundMatch, seq: int, t: int) -> None:
        cfg = self.cfg
        if self._phase == PHASE_LOCKED and self._current is not None:
            cur = self._current
            progressed = (
                match.tag == (cur.tag + 1) % cfg.modulus
                and all(match.markers[c].midx > cur.match.markers[c].midx for c in cfg.channels)
            )
            if progressed:
                # Close out the previous round's stripe before moving on.
                self._try_emit(cur, t)
                self._current = _ActiveRound(match=match, seq=seq, lock_tick=t)
                self._maybe_emit_stripe(t)
                return
            # A common round that does not follow the locked sequence is an
            # alignment break; record it and start the two-round recovery.
            loss = LossEvent(
                tick=t,
                occurrence_tick=match.first_tick,
                channel=cfg.channels[0],
                reason="alignment_violation",
                detail=(
                    f"common round tag {match.tag} (seq {seq}) does not follow locked "
                    f"round tag {cur.tag}; spread={match.spread}"
                ),
                expected_tag=(cur.tag + 1) % cfg.modulus,
                received_tag=match.tag,
            )
            self._record_loss(loss)
            self._begin_recovery_streak(match, seq)
            return

        # Searching: initial acquisition needs one round; recovery needs two
        # consecutive common rounds.
        if self._streak == 0:
            self._begin_recovery_streak(match, seq)
            if self._require_streak == 1:
                self._lock(match, seq, t, LockKind.INITIAL.value, required=1)
            return

        consecutive = (
            match.tag == (self._streak_tag + 1) % cfg.modulus
            and self._streak_midx is not None
            and all(match.markers[c].midx > self._streak_midx[c] for c in cfg.channels)
        )
        if consecutive:
            self._streak += 1
            self._streak_tag = match.tag
            self._streak_midx = {c: match.markers[c].midx for c in cfg.channels}
            if self._streak >= self._require_streak:
                self._lock(match, seq, t, LockKind.RELOCK.value, required=2)
                self._close_open_interval(t, match.tag)
        else:
            self._begin_recovery_streak(match, seq)

    def _begin_recovery_streak(self, match: RoundMatch, seq: int) -> None:
        self._streak = 1
        self._streak_tag = match.tag
        self._streak_midx = {c: match.markers[c].midx for c in self.cfg.channels}
        # seq is carried by the unwrapper state; nothing else needed.

    def _lock(self, match: RoundMatch, seq: int, t: int, kind: str, *, required: int) -> None:
        self._phase = PHASE_LOCKED
        self._require_streak = 1
        self._current = _ActiveRound(match=match, seq=seq, lock_tick=t)
        self._lock_events.append(
            LockEvent(
                tick=t,
                kind=kind,
                round_tag=match.tag,
                round_seq=seq,
                spread=match.spread,
                required_consecutive_rounds=required,
                marker_ticks={c: match.markers[c].arrival_tick for c in self.cfg.channels},
            )
        )
        self._maybe_emit_stripe(t)

    def _close_open_interval(self, t: int, tag: int) -> None:
        idx = self._open_interval_index
        if idx is None:
            return
        iv = self._intervals[idx]
        self._intervals[idx] = replace(
            iv,
            end_tick=t,
            relock_tick=t,
            relock_round_tag=tag,
        )
        self._open_interval_index = None

    # ------------------------------------------------------------- stripes
    def _maybe_emit_stripe(self, t: int) -> None:
        if self._phase == PHASE_LOCKED and self._current is not None:
            self._try_emit(self._current, t)

    def _try_emit(self, active: _ActiveRound, t: int) -> bool:
        cfg = self.cfg
        key = active.match.key
        if key in self._emitted:
            return True

        data_by_ch: dict[str, tuple[int, ...]] = {}
        for ch in cfg.channels:
            midx = active.match.markers[ch].midx
            segment = self._rt[ch].segments.get(midx, [])
            payloads = [s.payload for s in segment if s.kind is SymbolKind.DATA]
            if len(payloads) < cfg.data_per_stripe:
                return False
            data_by_ch[ch] = tuple(payloads[: cfg.data_per_stripe])

        d = cfg.data_per_stripe
        interleaved = tuple(
            data_by_ch[ch][k]
            for k in range(d)
            for ch in cfg.channels
        )
        draft = _StripeDraft(
            index=len(self._drafts),
            tag=active.tag,
            seq=active.seq,
            key=key,
            data=data_by_ch,
            interleaved=interleaved,
            emit_tick=t,
            lock_tick=active.lock_tick,
            match=active.match,
        )
        self._drafts.append(draft)
        self._emitted.add(key)
        return True

    def _flush_segments(self) -> None:
        for ch in self.cfg.channels:
            runtime = self._rt[ch]
            if runtime.last_marker is not None:
                runtime.segments[runtime.last_marker.midx] = runtime.cur

    def _build_stripes(self) -> tuple[tuple[Stripe, ...], list[CompensationAction]]:
        cfg = self.cfg
        stripes: list[Stripe] = []
        all_actions: list[CompensationAction] = []

        for draft in self._drafts:
            details: dict[str, ChannelStripeDetail] = {}
            stripe_actions: list[CompensationAction] = []

            for ch in cfg.channels:
                obs = draft.match.markers[ch]
                segment = self._rt[ch].segments.get(obs.midx, ())
                idle_counts: dict[int, int] = {}
                for sym in segment:
                    if sym.kind is SymbolKind.IDLE:
                        idle_counts[sym.group] = idle_counts.get(sym.group, 0) + 1

                next_obs: MarkerObs | None = None
                if obs.midx + 1 < len(self._rt[ch].markers):
                    candidate = self._rt[ch].markers[obs.midx + 1]
                    # Drift measurement is only valid across a consecutive
                    # marker round; a skipped/lost boundary is a loss event.
                    if candidate.tag == (obs.tag + 1) % cfg.modulus:
                        next_obs = candidate

                interval = (
                    next_obs.arrival_tick - obs.arrival_tick if next_obs is not None else None
                )
                decision_tick = next_obs.consume_tick if next_obs is not None else draft.emit_tick
                actions = self.compensator.evaluate(
                    channel=ch,
                    round_seq=draft.seq,
                    round_tag=draft.tag,
                    segment=segment,
                    interval=interval,
                    decision_tick=decision_tick,
                    cfg=cfg,
                )
                stripe_actions.extend(actions)
                details[ch] = ChannelStripeDetail(
                    channel=ch,
                    data=draft.data[ch],
                    idle_group_counts=dict(sorted(idle_counts.items())),
                    marker_arrival_tick=obs.arrival_tick,
                    next_marker_arrival_tick=next_obs.arrival_tick if next_obs else None,
                    marker_interval=interval,
                    compensation=actions,
                )

            all_actions.extend(stripe_actions)
            stripes.append(
                Stripe(
                    index=draft.index,
                    round_tag=draft.tag,
                    round_seq=draft.seq,
                    order=cfg.channels,
                    data=draft.data,
                    interleaved=draft.interleaved,
                    locked_at_tick=draft.lock_tick,
                    data_ready_tick=draft.emit_tick,
                    spread=draft.match.spread,
                    marker_arrival_ticks={
                        ch: draft.match.markers[ch].arrival_tick for ch in cfg.channels
                    },
                    channels=details,
                    compensation=tuple(stripe_actions),
                )
            )

        return tuple(stripes), all_actions

    def _append_initial_failure_if_needed(self, horizon: int) -> None:
        if self._lock_events:
            return
        logs = {ch: self._rt[ch].markers for ch in self.cfg.channels}
        relaxed = correlate_matches(logs, self.cfg, enforce_skew=False)
        if relaxed:
            best = min(relaxed, key=lambda m: m.spread)
            detail = (
                f"no common marker round satisfied spread < {self.cfg.marker_period // 2} "
                f"(2*spread < {self.cfg.marker_period}); best tag {best.tag} spread {best.spread} ticks "
                f"at ticks {best.first_tick}..{best.last_tick}"
            )
        else:
            detail = "no round with a marker tag present on every configured channel was observed"
        self._intervals.append(
            InvalidInterval(
                index=len(self._intervals),
                start_tick=0,
                end_tick=horizon,
                reason=LossReason.INITIAL_ACQUISITION_FAILED.value,
                detail=detail,
                loss=None,
            )
        )


def run_receiver(
    config: ReceiverConfig,
    streams: Mapping[str, ChannelInput],
    horizon: int | None = None,
) -> ReceiverResult:
    """Convenience wrapper around :class:`Receiver`."""
    return Receiver(config).run(streams, horizon=horizon)
