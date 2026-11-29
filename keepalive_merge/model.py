"""Offline merge of duplicated keepalive delivery across redundant links.

A probe group emits keepalives numbered with a ``period_seq`` counter.  During
a transport/domain switch the same group is temporarily delivered over two
links, so one logical period can produce up to two wire copies and must be
counted once.  The counter wraps at ``2**32``.  A sender restart opens a new
*start generation*; each generation carries a watermark ``epoch_base`` -- the
logical period at which its counter reads 0 -- which is what lets the merge read
wrapped wire values.  A device may be renamed across a restart, so an alias
table maps every old name to its current owner.

The merge is offline and evidence driven:

* a period with at least one wire copy is **received** (all extra copies are
  deduplicated and listed in the audit record);
* a period with no copy is **lost** only when a link that was already observing
  it has a *complete* record that is settled past it (``period`` below that
  record's history horizon) and no observing link can still deliver a late
  copy; a record that may have holes never turns its own silence into loss;
* everything else is **pending** -- "not at a settlement point yet".

A link's coverage ends where its record ends.  That end is never used to settle
a loss on another link's behalf: a link whose receive window stopped early has
no coverage for later periods, so it cannot witness their loss.

No I/O and no third-party dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "MODULUS",
    "MergeInputError",
    "Generation",
    "Packet",
    "LinkReport",
    "ProbeGroup",
    "Copy",
    "GroupStats",
    "GroupMerge",
    "MergeResult",
    "resolve_period",
    "merge_probe_groups",
]

#: Wire counter width; ``period_seq`` is interpreted modulo this value.
MODULUS = 1 << 32

_MISSING = object()


class MergeInputError(ValueError):
    """Raised for structurally inconsistent or ambiguous merge input."""


# ---------------------------------------------------------------------------
# input records (plain mappings with the same keys are accepted too)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Generation:
    """One start generation of a sender.

    ``epoch_base`` is the logical period at which this generation's counter
    reads 0 -- its watermark.  ``downtime_before`` is the number of logical
    periods immediately before this generation during which the sender was
    down; those periods are not part of the expected stream.  Watermarks must
    strictly increase with ``boot_epoch``.
    """

    boot_epoch: int
    epoch_base: int
    downtime_before: int = 0


@dataclass(frozen=True)
class Packet:
    """One wire copy observed by a link."""

    period_seq: int
    t_mono: Optional[float] = None
    boot_epoch: Optional[int] = None
    sender_id: Optional[str] = None


@dataclass(frozen=True)
class LinkReport:
    """The receive record of one sender device.

    Fields
    ------
    link_id:
        Identity of the reporting device; resolved through the alias table.
    packets:
        Wire copies this record observed.
    history_cutoff:
        Exclusive logical period: periods below it are final for this record.
    lateness:
        Permitted late delivery, in periods: the record is final below
        ``interval_end - lateness``.  Cannot be combined with
        ``history_cutoff``.
    live_from / live_until:
        Inclusive logical period span this record was observing.  A record with
        no packets must declare both; a record with packets defaults to the
        span of those packets, which treats unknown coverage as ended.
    completeness:
        ``"complete"`` when the record contains every packet the device got
        while live, ``"truncated"`` when it may have holes.
    """

    link_id: str
    packets: Tuple[Packet, ...] = ()
    history_cutoff: Optional[int] = None
    lateness: Optional[int] = None
    live_from: Optional[int] = None
    live_until: Optional[int] = None
    completeness: str = "complete"


@dataclass(frozen=True)
class ProbeGroup:
    """A probe group and the link records collected for it."""

    name: str
    boot_generations: Tuple[Generation, ...]
    links: Tuple[LinkReport, ...]


# ---------------------------------------------------------------------------
# result objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GroupStats:
    """Counts for one probe group inside the fixed observation interval."""

    name: str
    expected: int
    received: int
    lost: int
    pending: int
    counted_from: int
    counted_until: int

    @property
    def settled(self) -> int:
        """Periods whose outcome is final (``received`` or ``lost``)."""
        return self.received + self.lost

    def as_dict(self) -> Dict[str, Any]:
        return {
            "expected": self.expected,
            "received": self.received,
            "lost": self.lost,
            "pending": self.pending,
            "settled": self.settled,
            "counted_from": self.counted_from,
            "counted_until": self.counted_until,
        }

    def __getitem__(self, key: str) -> object:
        return self.as_dict()[key]


@dataclass(frozen=True)
class Copy:
    """One wire copy of one period, exactly as it entered the merge."""

    index: int
    link: str
    report_link: str
    sender_id: Optional[str]
    boot_epoch: int
    epoch_base: int
    raw_seq: int
    lap: int
    period: int
    t_mono: Optional[float]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "copy": self.index,
            "link": self.link,
            "report_link": self.report_link,
            "sender_id": self.sender_id,
            "boot_epoch": self.boot_epoch,
            "epoch_base": self.epoch_base,
            "period_seq": self.raw_seq,
            "lap": self.lap,
            "period": self.period,
            "t_mono": self.t_mono,
        }


@dataclass(frozen=True)
class GroupMerge:
    """Settled output for one probe group."""

    name: str
    stats: GroupStats
    interval: Tuple[int, int]
    generations: Tuple[int, ...]
    #: period -> audit record for every expected period
    basis: Dict[int, Dict[str, Any]]
    copies: Tuple[Copy, ...]
    #: declared downtime ranges inside the interval (not expected)
    gaps: Tuple[Tuple[int, int], ...]

    def trace(self, period: int) -> Dict[str, Any]:
        """Full audit record for one period; ``KeyError`` if not expected."""
        return self.basis[period]

    def rows(self) -> List[Dict[str, Any]]:
        """Compact one-row-per-period audit table."""
        rows = []
        for period in sorted(self.basis):
            record = self.basis[period]
            rows.append(
                {
                    "period": period,
                    "period_seq": {
                        copy["link"]: copy["period_seq"] for copy in record["copies"]
                    },
                    "generation": record["generation"],
                    "decision": record["decision"],
                    "copies": len(record["copies"]),
                    "links_with_copy": sorted(
                        {copy["link"] for copy in record["copies"]}
                    ),
                    "witnesses": list(record["witnesses"]),
                    "blocking_links": list(record["blocking_links"]),
                    "early_ended_links": list(record["early_ended_links"]),
                    "reason": record["reason"],
                }
            )
        return rows


@dataclass(frozen=True)
class MergeResult:
    """Result of merging one fixed observation interval for all groups."""

    interval: Tuple[int, int]
    groups: Tuple[GroupMerge, ...]
    notes: Tuple[str, ...]

    def stats(self) -> List[GroupStats]:
        return [group.stats for group in self.groups]

    def group(self, name: str) -> GroupMerge:
        for candidate in self.groups:
            if candidate.name == name:
                return candidate
        raise KeyError(name)

    @property
    def totals(self) -> GroupStats:
        return GroupStats(
            name="__total__",
            expected=sum(g.stats.expected for g in self.groups),
            received=sum(g.stats.received for g in self.groups),
            lost=sum(g.stats.lost for g in self.groups),
            pending=sum(g.stats.pending for g in self.groups),
            counted_from=min((g.stats.counted_from for g in self.groups), default=self.interval[0]),
            counted_until=max((g.stats.counted_until for g in self.groups), default=self.interval[1]),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "interval": {"start": self.interval[0], "end": self.interval[1]},
            "groups": [
                {
                    "name": g.name,
                    "stats": g.stats.as_dict(),
                    "gaps": [list(gap) for gap in g.gaps],
                    "rows": g.rows(),
                }
                for g in self.groups
            ],
            "totals": self.totals.as_dict(),
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# public helper
# ---------------------------------------------------------------------------


def resolve_period(seq_value: int, epoch_base: int, *, lap: int = 0) -> int:
    """Lift a wire ``period_seq`` to a dense logical period.

    ``epoch_base`` is the generation watermark (the logical period whose
    counter reads 0); ``lap`` is how many complete ``2**32`` counter wraps
    already happened inside the generation.  ``lap`` must be non-negative: a
    negative lap would place the packet before the generation's watermark.
    """
    base = _int(epoch_base, "epoch_base")
    value = _int(seq_value, "period_seq")
    if not 0 <= value < MODULUS:
        raise MergeInputError(
            f"period_seq {value} is not a valid 32-bit wire counter value"
        )
    wraps = _int(lap, "lap")
    if wraps < 0:
        raise MergeInputError(f"lap must be >= 0, got {wraps}")
    return base + wraps * MODULUS + value


# ---------------------------------------------------------------------------
# coercion
# ---------------------------------------------------------------------------


def _get(record: object, key: str, default: object = _MISSING) -> object:
    if isinstance(record, Mapping):
        if key in record:
            return record[key]
    elif hasattr(record, key):
        return getattr(record, key)
    if default is _MISSING:
        raise MergeInputError(f"missing required field {key!r} on {type(record).__name__}")
    return default


def _int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MergeInputError(f"{field_name} must be an int, got {type(value).__name__}")
    return int(value)


def _opt_int(value: object, field_name: str) -> Optional[int]:
    return None if value is None else _int(value, field_name)


def _number(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MergeInputError(f"{field_name} must be a number, got {type(value).__name__}")
    return float(value)


def _opt_number(value: object, field_name: str) -> Optional[float]:
    return None if value is None else _number(value, field_name)


def _wire_seq(value: object, field_name: str) -> int:
    if isinstance(value, bool):
        raise MergeInputError(f"{field_name} must be an int, got bool")
    if isinstance(value, int):
        seq = int(value)
    elif isinstance(value, str):
        try:
            seq = int(value.strip(), 10)
        except ValueError as exc:
            raise MergeInputError(
                f"{field_name} is not a decimal period number: {value!r}"
            ) from exc
    else:
        raise MergeInputError(f"{field_name} must be an int, got {type(value).__name__}")
    if not 0 <= seq < MODULUS:
        raise MergeInputError(f"{field_name} {seq} is not a valid 32-bit wire counter value")
    return seq


def _as_list(value: object, field_name: str) -> List[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise MergeInputError(f"{field_name} must be a list")
    return list(value)


class _AliasResolver:
    """Resolve alias tables, following chains and rejecting cycles."""

    def __init__(self, aliases: Optional[Mapping[str, str]]):
        self._map: Dict[str, str] = {}
        if aliases is None:
            return
        if not isinstance(aliases, Mapping):
            raise MergeInputError("aliases must be a mapping of alias -> link_id")
        for alias, owner in aliases.items():
            alias_id, owner_id = str(alias), str(owner)
            if not alias_id or not owner_id:
                raise MergeInputError("alias table entries must be non-empty strings")
            if alias_id in self._map:
                raise MergeInputError(f"alias {alias_id!r} is declared twice")
            self._map[alias_id] = owner_id

    def resolve(self, link_id: str) -> Tuple[str, Tuple[str, ...]]:
        chain: List[str] = []
        current = link_id
        while current in self._map:
            if current in chain:
                raise MergeInputError(
                    f"alias cycle detected: {' -> '.join(chain + [current])}"
                )
            chain.append(current)
            current = self._map[current]
        return current, tuple(chain)


# ---------------------------------------------------------------------------
# internal prepared model
# ---------------------------------------------------------------------------


@dataclass
class _Segment:
    """One link report, canonicalised through the alias table."""

    report_link: str
    order: int
    cutoff: int
    live_from: Optional[int]
    live_until: Optional[int]
    declared_from: bool
    declared_until: bool
    complete: bool
    observed: List[int] = field(default_factory=list)

    def covers(self, period: int) -> bool:
        return (
            self.live_from is not None
            and self.live_from <= period
            and self.live_until is not None
            and period <= self.live_until
        )


@dataclass
class _PreparedGroup:
    name: str
    generations: List[Generation]
    links: Dict[str, List[_Segment]]
    copies: List[Copy]
    notes: List[str]


# ---------------------------------------------------------------------------
# generations and expected layout
# ---------------------------------------------------------------------------


def _load_generations(name: str, raw: Sequence) -> List[Generation]:
    if not raw:
        raise MergeInputError(
            f"probe group {name!r}: at least one start generation is required"
        )
    seen_epochs: set = set()
    generations: List[Generation] = []
    for entry in raw:
        epoch = _int(_get(entry, "boot_epoch"), "boot_epoch")
        base = _int(_get(entry, "epoch_base"), "epoch_base")
        downtime = _int(_get(entry, "downtime_before", 0), "downtime_before")
        if downtime < 0:
            raise MergeInputError(
                f"probe group {name!r}: generation {epoch} has negative downtime_before"
            )
        if epoch in seen_epochs:
            raise MergeInputError(
                f"probe group {name!r}: start generation {epoch} is declared twice"
            )
        seen_epochs.add(epoch)
        generations.append(Generation(epoch, base, downtime))
    ordered = sorted(generations, key=lambda gen: gen.boot_epoch)
    for earlier, later in zip(ordered, ordered[1:]):
        if later.epoch_base <= earlier.epoch_base:
            raise MergeInputError(
                f"probe group {name!r}: generation watermarks must strictly increase "
                f"with boot_epoch; epoch {earlier.boot_epoch} has watermark "
                f"{earlier.epoch_base} but later epoch {later.boot_epoch} has "
                f"{later.epoch_base}"
            )
        if later.downtime_before >= later.epoch_base - earlier.epoch_base:
            raise MergeInputError(
                f"probe group {name!r}: generation {later.boot_epoch} declares "
                f"downtime_before {later.downtime_before}, which does not leave the "
                f"earlier generation any period between watermarks {earlier.epoch_base} "
                f"and {later.epoch_base}"
            )
    if ordered[0].downtime_before:
        raise MergeInputError(
            f"probe group {name!r}: the first generation {ordered[0].boot_epoch} cannot "
            f"declare downtime_before; no earlier generation can precede it"
        )
    return ordered


def _generation_lifetime_end(
    generations: Sequence[Generation], index: int, interval_end: int
) -> int:
    """Exclusive end of a generation's counter lifetime (before downtime)."""
    if index + 1 < len(generations):
        return generations[index + 1].epoch_base
    return max(interval_end, generations[index].epoch_base)


def _generation_end(
    generations: Sequence[Generation], index: int, interval_end: int
) -> int:
    """Exclusive end of the expected periods owned by generation ``index``."""
    if index + 1 < len(generations):
        following = generations[index + 1]
        return following.epoch_base - following.downtime_before
    return max(interval_end, generations[index].epoch_base)


def _layout(
    generations: Sequence[Generation], interval: Tuple[int, int]
) -> Tuple[List[Tuple[int, int, Generation]], List[Tuple[int, int]]]:
    """Expected ranges ``(start, end, generation)`` and downtime gap ranges."""
    lo, hi = interval
    ranges: List[Tuple[int, int, Generation]] = []
    gaps: List[Tuple[int, int]] = []
    for index, generation in enumerate(generations):
        start = max(lo, generation.epoch_base)
        if start >= hi:
            break
        end = min(hi, _generation_end(generations, index, hi))
        if start < end:
            ranges.append((start, end, generation))
        if index + 1 < len(generations):
            next_start = generations[index + 1].epoch_base
            if end < min(hi, next_start):
                gaps.append((end, min(hi, next_start)))
    return ranges, gaps


# ---------------------------------------------------------------------------
# resolving a wire value to a logical period
# ---------------------------------------------------------------------------


def _candidate_periods(
    raw_seq: int,
    generation: Generation,
    end: int,
    span: Optional[Tuple[Optional[int], Optional[int]]],
    interval: Tuple[int, int],
) -> List[Tuple[Generation, int, int]]:
    """Candidate ``(generation, period, lap)`` placements inside the window."""
    lo, hi = interval
    base = generation.epoch_base
    out: List[Tuple[Generation, int, int]] = []
    lap = max(0, -((base + raw_seq - lo) // MODULUS))
    while True:
        period = base + raw_seq + lap * MODULUS
        if period >= hi:
            break
        if period >= lo and period < end and (
            span is None
            or (
                (span[0] is None or period >= span[0])
                and (span[1] is None or period <= span[1])
            )
        ):
            out.append((generation, period, lap))
        lap += 1
        if lap > 3:  # the interval is shorter than one lap; more is impossible
            break
    return out


def _segment_span(segment: _Segment) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Declared liveness of one record, if any part of it was declared."""
    if not segment.declared_from and not segment.declared_until:
        return None
    return (
        segment.live_from if segment.declared_from else None,
        segment.live_until if segment.declared_until else None,
    )


def _resolve_report(
    name: str,
    report_link: str,
    entries: Sequence[Tuple[Any, int, Optional[int]]],
    generations: Sequence[Generation],
    interval: Tuple[int, int],
    span: Optional[Tuple[Optional[int], Optional[int]]],
    expected_periods: frozenset,
    notes: List[str],
) -> List[Optional[Tuple[Any, Generation, int, int]]]:
    """Resolve one record's packets to (packet, generation, period, lap).

    Packets are given in receive order.  A keepalive period is emitted once and
    never resent, so the logical period is non-decreasing within a record;
    that constraint, the record's declared liveness and the generation
    watermarks together disambiguate restarts and wraps.  Per packet:

    * a unique placement inside the observation interval and inside the
      record's declared liveness -> resolved;
    * no placement inside the observation interval -> recorded as a note; the
      packet is pre-interval history and is not counted;
    * a placement exists inside the interval only in declared downtime, outside
      the declared liveness, behind the previous resolved period, or several
      placements remain -> a structural contradiction or ambiguity, which
      raises instead of being guessed.
    """
    ends = [_generation_lifetime_end(generations, i, interval[1]) for i in range(len(generations))]
    known_epochs = {gen.boot_epoch for gen in generations}
    resolved: List[Optional[Tuple[Any, Generation, int, int]]] = []
    previous: Optional[int] = None
    for packet, raw_seq, tagged in entries:
        if tagged is not None and tagged not in known_epochs:
            raise MergeInputError(
                f"probe group {name!r} link {report_link!r}: packet is tagged with "
                f"boot_epoch {tagged}, which is not a declared start generation"
            )
        in_window: List[Tuple[Generation, int, int]] = []
        for index, generation in enumerate(generations):
            if tagged is not None and generation.boot_epoch != tagged:
                continue
            in_window.extend(
                _candidate_periods(raw_seq, generation, ends[index], None, interval)
            )
        if not in_window:
            notes.append(
                f"group {name!r} link {report_link!r}: period_seq {raw_seq} has no "
                f"placement inside the observation interval {interval}; not counted"
            )
            resolved.append(None)
            continue

        expected = [cand for cand in in_window if cand[1] in expected_periods]
        if not expected:
            periods = ", ".join(str(c[1]) for c in in_window)
            raise MergeInputError(
                f"probe group {name!r} link {report_link!r}: period_seq {raw_seq} "
                f"resolves only to period(s) {periods}, which fall inside a declared "
                f"sender downtime; a copy cannot exist there"
            )

        visible = expected
        if span is not None:
            visible = [
                cand for cand in visible
                if (span[0] is None or cand[1] >= span[0])
                and (span[1] is None or cand[1] <= span[1])
            ]
            if not visible:
                placements = ", ".join(f"period {c[1]}" for c in expected)
                raise MergeInputError(
                    f"probe group {name!r} link {report_link!r}: period_seq {raw_seq} "
                    f"({placements}) lies outside the record's declared liveness "
                    f"[{span[0]}, {span[1]}]; a record cannot hold a copy it says it "
                    f"was not observing"
                )

        if previous is not None:
            forward = [cand for cand in visible if cand[1] >= previous]
            if not forward:
                raise MergeInputError(
                    f"probe group {name!r} link {report_link!r}: period_seq {raw_seq} "
                    f"would move back from the already resolved period {previous}; a "
                    f"receive record's periods must be non-decreasing"
                )
            visible = forward

        unique: Dict[int, Tuple[Generation, int, int]] = {}
        for candidate in visible:
            unique.setdefault(candidate[1], candidate)
        if len(unique) > 1:
            placements = ", ".join(
                f"epoch {c[0].boot_epoch}->period {c[1]}" for c in unique.values()
            )
            raise MergeInputError(
                f"probe group {name!r} link {report_link!r}: period_seq {raw_seq} is "
                f"ambiguous ({placements}); declare the record's live span or tag the "
                f"packet with boot_epoch"
            )
        generation, period, lap = next(iter(unique.values()))
        resolved.append((packet, generation, period, lap))
        previous = period
    return resolved


# ---------------------------------------------------------------------------
# loading a link report
# ---------------------------------------------------------------------------


def _load_segment(
    group: str,
    report_link: str,
    order: int,
    raw_link: object,
    interval: Tuple[int, int],
    default_cutoff: int,
    hard_cutoff: Optional[int],
    notes: List[str],
) -> _Segment:
    declared = _opt_int(_get(raw_link, "history_cutoff", None), "history_cutoff")
    lateness = _opt_int(_get(raw_link, "lateness", None), "lateness")
    if declared is not None and lateness is not None:
        raise MergeInputError(
            f"probe group {group!r} link {report_link!r}: give history_cutoff or "
            f"lateness, not both"
        )
    if declared is not None:
        cutoff = declared
        if cutoff > interval[1]:
            notes.append(
                f"group {group!r} link {report_link!r}: history horizon {cutoff} clamped "
                f"to the fixed interval end {interval[1]}"
            )
            cutoff = interval[1]
        if cutoff > default_cutoff:
            notes.append(
                f"group {group!r} link {report_link!r}: its horizon {cutoff} is later than "
                f"the promised bound {default_cutoff}; the promise wins"
            )
            cutoff = default_cutoff
    elif lateness is not None:
        if lateness < 0:
            raise MergeInputError(
                f"probe group {group!r} link {report_link!r}: lateness must be >= 0"
            )
        own = max(interval[0], interval[1] - lateness)
        cutoff = min(own, default_cutoff)
    else:
        cutoff = default_cutoff

    if hard_cutoff is not None and cutoff > hard_cutoff:
        notes.append(
            f"group {group!r} link {report_link!r}: history horizon {cutoff} clamped to "
            f"the processing horizon {hard_cutoff}"
        )
        cutoff = hard_cutoff

    completeness = str(_get(raw_link, "completeness", "complete"))
    if completeness not in {"complete", "truncated"}:
        raise MergeInputError(
            f"probe group {group!r} link {report_link!r}: completeness must be "
            f"'complete' or 'truncated', got {completeness!r}"
        )

    live_from = _opt_int(_get(raw_link, "live_from", None), "live_from")
    live_until = _opt_int(_get(raw_link, "live_until", None), "live_until")
    if live_from is not None and live_until is not None and live_from > live_until:
        raise MergeInputError(
            f"probe group {group!r} link {report_link!r}: live_from {live_from} is after "
            f"live_until {live_until}"
        )

    return _Segment(
        report_link=report_link,
        order=order,
        cutoff=cutoff,
        live_from=live_from,
        live_until=live_until,
        declared_from=live_from is not None,
        declared_until=live_until is not None,
        complete=completeness == "complete",
    )


def _validate_segment(
    group: str,
    segment: _Segment,
    strict: bool,
    notes: List[str],
) -> None:
    observed = sorted(segment.observed)
    if not observed:
        if segment.live_from is None or segment.live_until is None:
            message = (
                f"group {group!r} link {segment.report_link!r}: a record with no packets "
                f"must declare live_from and live_until so its silence is bounded and "
                f"reviewable"
            )
            if strict:
                raise MergeInputError(message)
            notes.append(message + "; record ignored")
            segment.live_from = None
            segment.live_until = None
            segment.declared_from = False
            segment.declared_until = False
            segment.complete = False
        return

    if segment.live_from is None:
        segment.live_from = observed[0]
    if segment.live_until is None:
        segment.live_until = observed[-1]
    if segment.live_from > observed[0]:
        raise MergeInputError(
            f"group {group!r} link {segment.report_link!r}: live_from {segment.live_from} "
            f"is after its first copy at period {observed[0]}"
        )
    if segment.live_until < observed[-1]:
        raise MergeInputError(
            f"group {group!r} link {segment.report_link!r}: it holds a copy of period "
            f"{observed[-1]} but declares live_until {segment.live_until}"
        )


# ---------------------------------------------------------------------------
# preparation
# ---------------------------------------------------------------------------


def _prepare_group(
    group: object,
    *,
    resolver: _AliasResolver,
    interval: Tuple[int, int],
    default_cutoff: int,
    hard_cutoff: Optional[int],
    strict: bool,
) -> _PreparedGroup:
    name = str(_get(group, "name"))
    if not name:
        raise MergeInputError("probe group has an empty name")
    notes: List[str] = []

    generations = _load_generations(
        name, _as_list(_get(group, "boot_generations"), "boot_generations")
    )
    if interval[1] - interval[0] > MODULUS:
        raise MergeInputError("observation interval must be shorter than one counter lap")

    raw_links = _as_list(_get(group, "links"), "links")
    if not raw_links:
        raise MergeInputError(
            f"probe group {name!r}: at least one link report is required"
        )

    ranges, _ = _layout(generations, interval)
    expected_periods = set()
    for start, end, _gen in ranges:
        expected_periods.update(range(start, end))
    expected_periods = frozenset(expected_periods)

    segments_by_link: Dict[str, List[_Segment]] = {}
    seen_reports: set = set()
    canonical_of: List[str] = []
    for order, raw_link in enumerate(raw_links):
        report_link = str(_get(raw_link, "link_id"))
        if report_link in seen_reports:
            raise MergeInputError(
                f"probe group {name!r}: link report {report_link!r} appears twice"
            )
        seen_reports.add(report_link)
        canonical, chain = resolver.resolve(report_link)
        if chain:
            notes.append(
                f"group {name!r}: link report {report_link!r} is an alias of {canonical!r}"
            )
        segment = _load_segment(
            name, report_link, order, raw_link, interval, default_cutoff, hard_cutoff, notes
        )
        segments_by_link.setdefault(canonical, []).append(segment)
        canonical_of.append(canonical)

    copies: List[Copy] = []
    seen: Dict[Tuple[str, int], Copy] = {}
    for index, raw_link in enumerate(raw_links):
        report_link = str(_get(raw_link, "link_id"))
        canonical = canonical_of[index]
        own_segment = next(
            seg for seg in segments_by_link[canonical] if seg.report_link == report_link
        )
        span = _segment_span(own_segment)

        entries: List[Tuple[Any, int, Optional[int]]] = []
        for packet in _as_list(_get(raw_link, "packets", ()), "packets"):
            raw_seq = _wire_seq(_get(packet, "period_seq"), "period_seq")
            tagged = _opt_int(_get(packet, "boot_epoch", None), "boot_epoch")
            sender_raw = _get(packet, "sender_id", None)
            if sender_raw is not None:
                sender_owner, chain = resolver.resolve(str(sender_raw))
                if chain:
                    notes.append(
                        f"group {name!r}: packet sender {sender_raw!r} is an alias of "
                        f"{sender_owner!r}"
                    )
                if sender_owner != canonical:
                    raise MergeInputError(
                        f"probe group {name!r}: link report {report_link!r} (owner "
                        f"{canonical!r}) carries a packet whose sender resolves to "
                        f"{sender_owner!r}; the record's identity must match its packets"
                    )
            entries.append((packet, raw_seq, tagged))

        resolved = _resolve_report(
            name, report_link, entries, generations, interval, span,
            expected_periods, notes,
        )
        for entry, result in zip(entries, resolved):
            if result is None:
                continue
            packet, generation, period, lap = result
            sender_raw = _get(packet, "sender_id", None)
            sender_id = None if sender_raw is None else str(sender_raw)
            key = (canonical, period)
            previous = seen.get(key)
            raw_seq = _wire_seq(_get(packet, "period_seq"), "period_seq")
            if previous is not None:
                raise MergeInputError(
                    f"probe group {name!r} link {canonical!r}: period {period} is "
                    f"recorded more than once (copies {previous.index} and "
                    f"{len(copies)}); a receive record holds at most one packet per "
                    f"period per link"
                )

            copy = Copy(
                index=len(copies),
                link=canonical,
                report_link=report_link,
                sender_id=sender_id,
                boot_epoch=generation.boot_epoch,
                epoch_base=generation.epoch_base,
                raw_seq=raw_seq,
                lap=lap,
                period=period,
                t_mono=_opt_number(_get(packet, "t_mono", None), "t_mono"),
            )
            copies.append(copy)
            seen[key] = copy
            own_segment.observed.append(period)

    copies.sort(
        key=lambda c: (
            c.period,
            c.t_mono if c.t_mono is not None else float("-inf"),
            c.link,
            c.raw_seq,
            c.index,
        )
    )
    copies = [
        Copy(
            index=i,
            link=c.link,
            report_link=c.report_link,
            sender_id=c.sender_id,
            boot_epoch=c.boot_epoch,
            epoch_base=c.epoch_base,
            raw_seq=c.raw_seq,
            lap=c.lap,
            period=c.period,
            t_mono=c.t_mono,
        )
        for i, c in enumerate(copies)
    ]

    for segments in segments_by_link.values():
        segments.sort(key=lambda seg: (seg.order, seg.report_link))
        for segment in segments:
            _validate_segment(name, segment, strict, notes)

    for copy in copies:
        if copy.period not in expected_periods:  # pragma: no cover - guarded above
            raise MergeInputError(
                f"probe group {name!r}: copy of period {copy.period} (link {copy.link!r}) "
                f"was resolved outside the expected periods"
            )

    return _PreparedGroup(
        name=name, generations=generations, links=segments_by_link, copies=copies, notes=notes
    )


# ---------------------------------------------------------------------------
# classification and settlement
# ---------------------------------------------------------------------------


def _classify(period: int, links: Mapping[str, Sequence[_Segment]]) -> Dict[str, Any]:
    witnesses: List[str] = []
    blocking: List[str] = []
    early_ended: List[str] = []
    not_started: List[str] = []
    truncated: List[str] = []
    no_coverage: List[str] = []
    states: Dict[str, Dict[str, Any]] = {}

    for link_id in sorted(links):
        segments = links[link_id]
        covering = [seg for seg in segments if seg.covers(period)]
        state: Dict[str, Any] = {
            "covering": bool(covering),
            "segments": [
                {
                    "report_link": seg.report_link,
                    "live_from": seg.live_from,
                    "live_until": seg.live_until,
                    "history_cutoff": seg.cutoff,
                    "completeness": "complete" if seg.complete else "truncated",
                }
                for seg in segments
            ],
        }
        if covering:
            untrusted = [seg for seg in covering if period >= seg.cutoff]
            trusted = [seg for seg in covering if period < seg.cutoff]
            complete = [seg for seg in trusted if seg.complete]
            if untrusted:
                blocking.append(link_id)
                verdict = "blocking"
            elif complete and len(complete) == len(trusted):
                witnesses.append(link_id)
                verdict = "witness"
            else:
                truncated.append(link_id)
                verdict = "truncated"
            state["verdict"] = verdict
            state["settled"] = not untrusted
            state["complete"] = bool(complete)
        else:
            if segments and all(
                seg.live_until is not None and seg.live_until < period for seg in segments
            ):
                early_ended.append(link_id)
                verdict = "early_ended"
            elif segments and all(
                seg.live_from is not None and seg.live_from > period for seg in segments
            ):
                not_started.append(link_id)
                verdict = "not_started"
            else:
                no_coverage.append(link_id)
                verdict = "no_coverage"
            state["verdict"] = verdict
            state["settled"] = False
            state["complete"] = False
        states[link_id] = state

    return {
        "link_states": states,
        "witnesses": witnesses,
        "blocking_links": blocking,
        "early_ended_links": early_ended,
        "not_started_links": not_started,
        "truncated_links": truncated,
        "no_coverage_links": no_coverage,
    }


def _decide(period: int, classified: Mapping[str, Any]) -> Tuple[str, str]:
    """Classify a copy-less period from the covering records only.

    Loss is a claim that *no* line delivered the period.  It therefore needs
    every line that was observing the period to have a complete record that is
    already settled past it.  A link that was not observing the period at all
    (started later, or already ended) cannot contradict that, so it is ignored
    rather than treated as a blocker.
    """
    if classified["blocking_links"]:
        return "pending", (
            f"live link(s) {', '.join(classified['blocking_links'])} have not settled "
            f"past period {period} (history horizon <= {period}); a late copy may still "
            f"arrive"
        )
    if classified["truncated_links"]:
        return "pending", (
            f"link(s) {', '.join(classified['truncated_links'])} were observing period "
            f"{period} but their record may have holes, so silence is not yet evidence "
            f"of loss"
        )
    if classified["witnesses"]:
        return "lost", (
            f"every link observing period {period} "
            f"({', '.join(classified['witnesses'])}) has a complete, settled record with "
            f"no copy"
        )
    if classified["early_ended_links"]:
        return "pending", (
            f"link(s) {', '.join(classified['early_ended_links'])} ended before period "
            f"{period}; their early receive window cannot settle it"
        )
    if classified["not_started_links"]:
        return "pending", (
            f"link(s) {', '.join(classified['not_started_links'])} had not started "
            f"observing period {period} and no settled link covers it"
        )
    return "pending", "no link was observing this period"


def _settle(prepared: _PreparedGroup, *, interval: Tuple[int, int]) -> GroupMerge:
    name = prepared.name
    ranges, gaps = _layout(prepared.generations, interval)

    copies_by_period: Dict[int, List[Copy]] = {}
    for copy in prepared.copies:
        copies_by_period.setdefault(copy.period, []).append(copy)

    basis: Dict[int, Dict[str, Any]] = {}
    received = lost = pending = 0

    for start, end, generation in ranges:
        for period in range(start, end):
            copies_here = copies_by_period.get(period, ())
            if copies_here:
                received += 1
                classified = {
                    "witnesses": [],
                    "blocking_links": [],
                    "early_ended_links": [],
                    "not_started_links": [],
                    "truncated_links": [],
                    "no_coverage_links": [],
                    "link_states": {},
                }
                decision = "received"
                reason = (
                    f"period {period} delivered by {len(copies_here)} wire copy(ies) from "
                    f"link(s) {', '.join(sorted({c.link for c in copies_here}))}; "
                    f"duplicate delivery counts once"
                )
            else:
                classified = _classify(period, prepared.links)
                decision, reason = _decide(period, classified)
                if decision == "lost":
                    lost += 1
                    if classified["early_ended_links"]:
                        reason += (
                            f"; link(s) {', '.join(classified['early_ended_links'])} "
                            f"ended early and were not used as witnesses"
                        )
                else:
                    pending += 1

            basis[period] = {
                "period": period,
                "period_seq": {copy.link: copy.raw_seq for copy in copies_here},
                "generation": generation.boot_epoch,
                "epoch_base": generation.epoch_base,
                "decision": decision,
                "copies": [copy.as_dict() for copy in copies_here],
                "witnesses": list(classified["witnesses"]) if decision == "lost" else [],
                "blocking_links": list(classified["blocking_links"]),
                "early_ended_links": list(classified["early_ended_links"]),
                "not_started_links": list(classified["not_started_links"]),
                "truncated_links": list(classified["truncated_links"]),
                "link_states": classified["link_states"],
                "reason": reason,
            }

    if ranges:
        counted_from = ranges[0][0]
        counted_until = ranges[-1][1]
    else:
        # no period of this group is expected inside the interval
        counted_from = interval[0]
        counted_until = interval[0]

    stats = GroupStats(
        name=name,
        expected=len(basis),
        received=received,
        lost=lost,
        pending=pending,
        counted_from=counted_from,
        counted_until=counted_until,
    )
    if stats.settled + stats.pending != stats.expected:  # pragma: no cover
        raise AssertionError(f"internal accounting error for group {name!r}")

    return GroupMerge(
        name=name,
        stats=stats,
        interval=(counted_from, counted_until),
        generations=tuple(gen.boot_epoch for gen in prepared.generations),
        basis=basis,
        copies=tuple(prepared.copies),
        gaps=tuple(gaps),
    )


# ---------------------------------------------------------------------------
# public entry point
# ---------------------------------------------------------------------------


def merge_probe_groups(
    groups: Iterable,
    *,
    interval: Tuple[int, int],
    aliases: Optional[Mapping[str, str]] = None,
    lateness: int = 0,
    settle_until: Optional[int] = None,
    strict: bool = True,
) -> MergeResult:
    """Merge one fixed observation interval of duplicated keepalive delivery.

    Parameters
    ----------
    groups:
        Iterable of :class:`ProbeGroup` values (mappings or attribute objects
        with the same fields are accepted).
    interval:
        ``(start_period, end_period)`` in logical periods, half-open.  Only
        periods covered by a declared generation and not inside declared
        downtime are expected.
    aliases:
        Global ``{alias -> link_id}`` table applied to link report ids.  Chains
        are followed; cycles are rejected.  Two reports may resolve to the same
        physical link (a rename across a restart); they are kept as separate
        segments so each keeps its own liveness and horizon.
    lateness:
        Promised late-delivery bound in periods.  A record is final for periods
        below ``interval_end - lateness`` unless it declares its own, tighter
        horizon.
    settle_until:
        Optional processing horizon (exclusive period).  No record is trusted
        past it, so later periods stay pending.
    strict:
        ``True`` (default) rejects evidence that cannot be audited: a silent
        record with no liveness bounds.  ``False`` downgrades that to a note.
        Structural errors and ambiguous packets always raise.

    Returns
    -------
    MergeResult
        Per-group counts plus, for every expected period, a ``basis`` record
        containing the wire copies, resolved generation and lap, per-link state
        and a human-readable reason, so every decision can be reviewed line by
        line.
    """
    if not isinstance(interval, (tuple, list)) or len(interval) != 2:
        raise MergeInputError("interval must be a (start_period, end_period) pair")
    start_p = _int(interval[0], "interval.start")
    end_p = _int(interval[1], "interval.end")
    if start_p > end_p:
        raise MergeInputError(
            f"observation interval is inverted: start {start_p} > end {end_p}"
        )
    if end_p - start_p > MODULUS:
        raise MergeInputError(
            "observation interval must be shorter than one 2**32 counter lap"
        )

    late = _int(lateness, "lateness")
    if late < 0:
        raise MergeInputError(f"lateness must be >= 0, got {late}")
    horizon = _opt_int(settle_until, "settle_until")
    default_cutoff = max(start_p, end_p - late)
    if horizon is not None:
        default_cutoff = min(default_cutoff, max(start_p, horizon))

    resolver = _AliasResolver(aliases)
    prepared_groups: List[_PreparedGroup] = []
    notes: List[str] = []
    names: set = set()
    for group in groups:
        prepared = _prepare_group(
            group,
            resolver=resolver,
            interval=(start_p, end_p),
            default_cutoff=default_cutoff,
            hard_cutoff=horizon,
            strict=strict,
        )
        if prepared.name in names:
            raise MergeInputError(f"probe group {prepared.name!r} appears twice")
        names.add(prepared.name)
        prepared_groups.append(prepared)
        notes.extend(prepared.notes)

    merged = tuple(_settle(group, interval=(start_p, end_p)) for group in prepared_groups)
    return MergeResult(interval=(start_p, end_p), groups=merged, notes=tuple(notes))
