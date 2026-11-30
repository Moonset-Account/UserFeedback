"""The preservation-deadline engine.

Everything here is a pure function of (corpus, item, observation time).  No
state is carried between calls, so the same question asked later must produce
the same answer — that is what makes historical playback defensible, and it is
asserted directly in the tests.

Availability vs. legal effect
=============================
Two independent clocks are kept on every notice and never collapsed:

* **effective** — when the issuing institution's order takes legal effect.  A
  civil date is resolved to 00:00 *in the issuing institution's zone*, so a
  replay months later (possibly across a DST change) sees the same instant.
* **received** — when the accessor actually received the notice (实收时间).  An
  accessor cannot act on paper it does not hold, so a notice becomes
  *actionable* only at

      available = max(effective, received_at)

  ``received_at=None`` means "no evidence of delay" and yields
  ``available = effective``.  This is what lets a late-arriving receipt delay
  the effect of an order that already took effect in the issuer's world.

Binding stack
=============
For item ``I`` observed at ``T`` the stack is every directive reaching ``I``:

* **own** – written on ``I`` itself (``accessor is None``, ``source_item == I``);
* **override** – written on an ancestor but explicitly designated
  ``accessor == I`` — the "revision that overrides this copy";
* **inherited** – the *snapshot* of the parent's binding stack at the instant
  ``I`` was established.  The snapshot is frozen: later revisions of the
  original do not propagate.  Directives inside it still evolve by their own
  dates (a hold can run out; a release inside the snapshot can itself lapse),
  because that is intrinsic to those directives, not a new revision.

Only directives with ``available <= T`` are on the stack.

In force
========
A directive is *in force* at ``T`` iff ``T`` is inside its window and no
release directive on the same stack that targets it is itself in force.
Release-vs-release resolves recursively: a release of a release re-holds the
item, and when that higher release lapses the lower release's suspension is
automatically restored (题面: 解除指令失效会使上一级暂停恢复).

Horizon of a hold
=================
A ``preserve`` obstructs until its *horizon*:

* ``hold_until`` — an absolute aware instant, taken as given; or
* ``hold_through`` — a civil date in the issuer's zone.  The item may move at
  the start of the **first working day strictly after** that date, per the
  issuer's calendar.  A weekend/holiday/ad-hoc closure therefore *extends* the
  floor to the next open day, while a declared temporary working day (makeup)
  *shortens* it (e.g. holding "through Friday" when Saturday is a makeup
  working day frees the item Saturday 00:00 local instead of Monday).
* open-ended when neither is given.

``extend`` renews a hold: the most recently effective live extend wins, and if
it lapses the next one back is restored.  Extends are not independent holds.

Earliest transferable moment
============================
The latest horizon among live holds.  If every horizon is finite the moment is
determinate.  If any live hold is open-ended the item cannot be certified
transferable and the verdict is ``undetermined``.  With no live hold the item is
``clear`` and may move at ``T``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from .errors import DataError, EvaluationError, InputError, OutOfRangeError
from .model import Corpus, Directive
from .timeutil import canonical, instant_key, parse_instant
from .verdict import (
    Basis,
    Obstruction,
    ReleaseView,
    STATUS_CLEAR,
    STATUS_PRESERVED,
    STATUS_UNDETERMINED,
    Verdict,
)

_OWN = "own"
_INHERITED = "inherited"
_OVERRIDE = "override"


@dataclass(frozen=True)
class _Entry:
    """One directive as it appears on a particular item's binding stack."""

    directive: Directive
    origin: str
    effective: datetime          # legal effective instant (issuer zone resolved)
    available: datetime          # max(effective, received_at): actionable from here
    inherited_at: Optional[datetime] = None
    established_from: Optional[str] = None

    @property
    def id(self) -> str:
        return self.directive.directive_id

    @property
    def kind(self) -> str:
        return self.directive.kind

    @property
    def key(self) -> Tuple[str, str]:
        return (self.id, self.origin)


class Engine:
    """Answers "may this item move yet, and if so when?" at any observation time."""

    def __init__(
        self,
        corpus: Corpus,
        *,
        ignore_receipt: bool = False,
        observation: Optional[datetime] = None,
    ) -> None:
        self.corpus = corpus
        self.ignore_receipt = ignore_receipt
        self.observation = canonical(parse_instant(observation, "observation")) if observation else None
        self._validate_graph()

    # ------------------------------------------------------------------ setup
    def _validate_graph(self) -> None:
        by_id = {d.directive_id: d for d in self.corpus.all_directives()}
        for d in by_id.values():
            if d.target is None:
                continue
            if d.target == d.directive_id:
                raise DataError("self_target", f"directive {d.directive_id!r} targets itself")
            if d.target not in by_id:
                raise DataError("unknown_target", f"directive {d.directive_id!r}: target {d.target!r} unknown")
        for start in by_id:
            seen: List[str] = []
            cursor: Optional[str] = start
            while cursor is not None and cursor in by_id:
                if cursor in seen:
                    raise DataError("target_cycle", f"directive target cycle: {' -> '.join(seen + [cursor])}")
                seen.append(cursor)
                cursor = by_id[cursor].target

    # -------------------------------------------------------------- public API
    def verdict(self, item_id: str, at: Optional[datetime] = None, *, verify_recomputable: bool = False) -> Verdict:
        observation = self._observation(at)
        verdict = self._resolve(item_id, observation, {})
        if verify_recomputable:
            verdict = self._with_recompute_flag(verdict)
        return verdict

    def verdicts(self, at: Optional[datetime] = None) -> Dict[str, Verdict]:
        observation = self._observation(at)
        cache: Dict[Tuple[str, datetime], List[_Entry]] = {}
        return {item_id: self._resolve(item_id, observation, cache) for item_id in self.corpus.documents}

    def obstructions(self, item_id: str, at: Optional[datetime] = None) -> Tuple[Obstruction, ...]:
        return self.verdict(item_id, at).obstructions

    def earliest_transfer(self, item_id: str, at: Optional[datetime] = None) -> Optional[datetime]:
        return self.verdict(item_id, at).earliest_transfer

    def timeline(
        self,
        item_id: str,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
    ) -> List[Verdict]:
        """Verdict at every instant at which the answer can change.

        Candidate instants: effective/available/expiry/horizon-end of every
        directive reachable from the item, plus copy-establishment times along
        its lineage.  Each candidate is evaluated at the instant itself and one
        microsecond later, which captures "just became effective" without
        sampling a continuous domain.
        """
        if item_id not in self.corpus.documents:
            raise InputError("unknown_item", f"item {item_id!r} is not in the corpus")
        points = set()
        for entry in self._raw_stack(item_id):
            d = entry.directive
            points.add(entry.effective)
            points.add(entry.available)
            expiry = d.expiry_instant()
            if expiry is not None:
                points.add(expiry)
            horizon_end = self._spec_end(d)
            if horizon_end is not None:
                points.add(horizon_end)
            if entry.inherited_at is not None:
                points.add(entry.inherited_at)
        for ancestor in self.corpus.lineage_ancestors(item_id):
            doc = self.corpus.documents[ancestor]
            if doc.copy_established_at is not None:
                points.add(canonical(doc.copy_established_at))
        probes = set()
        for p in points:
            probes.add(p)
            probes.add(p + timedelta(microseconds=1))
        ordered = sorted(probes)
        if start is not None:
            lo = canonical(parse_instant(start, "start"))
            ordered = [p for p in ordered if p >= lo]
        if end is not None:
            hi = canonical(parse_instant(end, "end"))
            ordered = [p for p in ordered if p <= hi]
        shared: Dict[Tuple[str, datetime], List[_Entry]] = {}
        return [self._resolve(item_id, p, shared) for p in ordered]

    def assert_recomputable(self, item_id: str, at: Optional[datetime] = None) -> bool:
        """Replay from facts actionable by ``at``; require the identical verdict.

        An item that did not yet exist at ``at`` is consistent with a replay in
        which it is absent: there is nothing to transfer, and the live engine
        also reports it as provisionally clear only because its lineage facts
        are in the future.  Such a truncation is therefore accepted.
        """
        observation = self._observation(at)
        direct = self._resolve(item_id, observation, {})
        replay_corpus = cut_corpus(self.corpus, observation)
        if item_id not in replay_corpus.documents:
            return True
        replay = Engine(replay_corpus, ignore_receipt=self.ignore_receipt)
        replay_verdict = replay._resolve(item_id, observation, {})
        if (direct.status, instant_key(direct.earliest_transfer)) != (
            replay_verdict.status,
            instant_key(replay_verdict.earliest_transfer),
        ):
            raise EvaluationError(
                "recompute_mismatch",
                f"item {item_id!r} at {observation.isoformat()}: live verdict "
                f"({direct.status}, {direct.earliest_transfer}) disagrees with replay "
                f"({replay_verdict.status}, {replay_verdict.earliest_transfer})",
            )
        return True

    # ------------------------------------------------------------ observation
    def _observation(self, at: Optional[datetime]) -> datetime:
        if at is None:
            if self.observation is None:
                raise InputError("missing_observation", "no observation time: pass at= or set engine.observation")
            return self.observation
        parsed = parse_instant(at, "at")
        if parsed is None:
            raise OutOfRangeError("missing_observation", "observation time required")
        return canonical(parsed)

    # ------------------------------------------------------------- resolution
    def _resolve(self, item_id: str, observation: datetime, cache: Dict) -> Verdict:
        if item_id not in self.corpus.documents:
            raise InputError("unknown_item", f"item {item_id!r} is not in the corpus")
        entries = self._stack(item_id, observation, cache)

        by_target: Dict[str, List[_Entry]] = {}
        for entry in entries:
            if entry.directive.target is not None:
                by_target.setdefault(entry.directive.target, []).append(entry)

        memo: Dict[str, bool] = {}
        releases = self._release_views(entries, observation, by_target, memo)

        holds = [e for e in entries if e.kind == "preserve"]
        live_holds = [e for e in holds if self._in_force(e, observation, by_target, memo)]

        obstructions: List[Obstruction] = []
        horizons: List[Optional[datetime]] = []
        undetermined: List[str] = []
        for hold in sorted(live_holds, key=lambda e: instant_key(e.effective)):
            horizon, drivers = self._horizon(hold, observation, by_target, memo)
            horizons.append(horizon)
            obstructions.append(Obstruction(hold.id, hold.kind, horizon, tuple(drivers)))
            if horizon is None:
                undetermined.append(f"directive {hold.id} is an open-ended hold with no determinable end")

        if not live_holds:
            status, earliest = STATUS_CLEAR, observation
        elif any(h is None for h in horizons):
            status, earliest = STATUS_UNDETERMINED, None
        else:
            status, earliest = STATUS_PRESERVED, max(horizons)

        return Verdict(
            item_id=item_id,
            observation=observation,
            status=status,
            earliest_transfer=earliest,
            obstructions=tuple(obstructions),
            basis=self._basis(entries, observation, by_target, memo),
            releases=releases,
            undetermined_reasons=tuple(undetermined),
        )

    # -- stack construction ---------------------------------------------------
    def _stack(self, item_id: str, at: datetime, cache: Dict) -> List[_Entry]:
        key = (item_id, at)
        if key in cache:
            return cache[key]
        chosen: Dict[Tuple[str, str], _Entry] = {}
        for entry in self._direct_entries(item_id):
            if entry.effective <= at and self._received_by(entry.directive, at):
                chosen[entry.key] = entry
        doc = self.corpus.documents[item_id]
        if doc.copied_from is not None:
            snapshot_at = canonical(doc.copy_established_at)
            if snapshot_at <= at:
                for parent_entry in self._stack(doc.copied_from, snapshot_at, cache):
                    inherited = _Entry(
                        directive=parent_entry.directive,
                        origin=_INHERITED,
                        effective=parent_entry.effective,
                        available=parent_entry.available,
                        inherited_at=snapshot_at,
                        established_from=doc.copied_from,
                    )
                    chosen.setdefault(inherited.key, inherited)
        result = sorted(chosen.values(), key=lambda e: (instant_key(e.effective), e.origin, e.id))
        cache[key] = result
        return result

    def _direct_entries(self, item_id: str) -> List[_Entry]:
        out: List[_Entry] = []
        for d in self.corpus.directives_bound_to(item_id):
            effective = d.effective_instant(self.corpus.zone_for(d))
            received = d.received_at
            available = effective
            if not self.ignore_receipt and received is not None:
                received_utc = canonical(received)
                if received_utc > available:
                    available = received_utc
            origin = _OWN if d.accessor is None else _OVERRIDE
            out.append(_Entry(directive=d, origin=origin, effective=effective, available=available))
        return out

    def _received_by(self, d: Directive, at: datetime) -> bool:
        """A notice is actionable only once received (unless receipt is ignored).

        ``received_at=None`` means no receipt evidence: it is taken as known at
        its effective instant.  This default is documented and tested.
        """
        if self.ignore_receipt or d.received_at is None:
            return True
        return canonical(d.received_at) <= at

    def _raw_stack(self, item_id: str) -> List[_Entry]:
        """All entries reachable from ``item_id`` regardless of observation."""
        out: List[_Entry] = list(self._direct_entries(item_id))
        doc = self.corpus.documents[item_id]
        if doc.copied_from is not None:
            inherited_at = canonical(doc.copy_established_at)
            for parent_entry in self._raw_stack(doc.copied_from):
                out.append(
                    _Entry(
                        directive=parent_entry.directive,
                        origin=_INHERITED,
                        effective=parent_entry.effective,
                        available=parent_entry.available,
                        inherited_at=inherited_at,
                        established_from=doc.copied_from,
                    )
                )
        return out

    # -- force / horizon ------------------------------------------------------
    def _in_force(
        self,
        entry: _Entry,
        at: datetime,
        by_target: Dict[str, List[_Entry]],
        memo: Dict[str, bool],
        visiting: frozenset = frozenset(),
    ) -> bool:
        key = f"{entry.id}@{entry.origin}"
        if key in memo:
            return memo[key]
        if key in visiting:  # defensive; graph cycles are rejected up front
            return False
        d = entry.directive
        if entry.available > at:
            memo[key] = False
            return False
        expiry = d.expiry_instant()
        if expiry is not None and at >= expiry:
            memo[key] = False
            return False
        if d.kind == "preserve":
            horizon, _ = self._horizon(entry, at, by_target, memo, visiting)
            if horizon is not None and at >= horizon:
                memo[key] = False
                return False
        visiting = visiting | {key}
        for rel in by_target.get(d.directive_id, ()):
            if rel.kind == "release" and self._in_force(rel, at, by_target, memo, visiting):
                memo[key] = False
                return False
        memo[key] = True
        return True

    def _horizon(
        self,
        entry: _Entry,
        at: datetime,
        by_target: Dict[str, List[_Entry]],
        memo: Dict[str, bool],
        visiting: frozenset = frozenset(),
    ) -> Tuple[Optional[datetime], List[str]]:
        """Effective end of a hold, following live renewals (``extend``)."""
        d = entry.directive
        base = self._spec_end(d)
        extends = [
            e
            for e in by_target.get(d.directive_id, ())
            if e.kind == "extend" and self._in_force(e, at, by_target, memo, visiting)
        ]
        if not extends:
            return base, []
        extends.sort(key=lambda e: (instant_key(e.effective), e.directive.issued_index))
        chosen = extends[-1]
        sub, sub_drivers = self._horizon(chosen, at, by_target, memo, visiting)
        drivers = [chosen.id] + sub_drivers
        # A renewal can only push the horizon later, never earlier: an
        # indefinite (open-ended) term on either side stays indefinite, because a
        # date on the other side cannot establish a determinate end.
        if sub is None or base is None:
            return None, drivers
        return max(base, sub), drivers

    def _spec_end(self, d: Directive) -> Optional[datetime]:
        """The instant a hold's own terms stop protecting the item.

        The *term* is ``hold_until`` (absolute) or the first working day after
        ``hold_through`` (civil, issuer zone).  The directive's own
        ``expiry_at`` caps this: once an instruction has lapsed it grants
        nothing further, even if the term it stated ran longer.  Taking the
        minimum keeps the reported horizon honest — the item is shown as held
        exactly as long as the instruction can actually protect it, instead of
        reporting a longer date and then silently dropping the order.
        """
        end: Optional[datetime] = None
        if d.hold_until is not None:
            end = canonical(d.hold_until)
        elif d.hold_through is not None:
            end = self._date_floor_end(d)
        expiry = d.expiry_instant()
        if expiry is not None:
            end = expiry if end is None else min(end, expiry)
        return end

    def _date_floor_end(self, d: Directive) -> datetime:
        """Start of the first working day strictly after a civil ``hold_through``.

        The date is read in the *issuing institution's* zone, so the resulting
        instant is the one and only place a civil bound crosses a timezone.  The
        calendar can move the floor in either direction: a closed day pushes it
        later, a declared temporary working day pulls it earlier.
        """
        zone = self.corpus.zone_for(d)
        calendar = self.corpus.calendar_for(d)
        working = calendar.next_working_day(d.hold_through + timedelta(days=1))
        return canonical(datetime.combine(working, datetime.min.time(), tzinfo=zone))

    # -- reporting ------------------------------------------------------------
    def _release_views(
        self,
        entries: Sequence[_Entry],
        at: datetime,
        by_target: Dict[str, List[_Entry]],
        memo: Dict[str, bool],
    ) -> Tuple[ReleaseView, ...]:
        views: List[ReleaseView] = []
        for entry in entries:
            d = entry.directive
            if d.kind != "release":
                continue
            active = self._in_force(entry, at, by_target, memo, frozenset())
            reason = None if active else self._inactive_reason(entry, at, by_target, memo)
            views.append(
                ReleaseView(
                    directive_id=d.directive_id,
                    target=d.target,
                    effective_at=entry.effective,
                    expiry_at=d.expiry_instant(),
                    active=active,
                    ineffective_reason=reason,
                )
            )
        views.sort(key=lambda v: v.directive_id)
        return tuple(views)

    def _inactive_reason(self, entry: _Entry, at: datetime, by_target, memo) -> str:
        d = entry.directive
        if entry.available > at:
            return f"not yet available until {entry.available.isoformat()}"
        expiry = d.expiry_instant()
        if expiry is not None and at >= expiry:
            return f"lapsed at {expiry.isoformat()}"
        if d.kind in ("preserve", "extend"):
            end = self._spec_end(d)
            if end is not None and at >= end:
                return f"term ended at {end.isoformat()}"
        for rel in by_target.get(d.directive_id, ()):
            if rel.kind == "release" and self._in_force(rel, at, by_target, memo, frozenset()):
                return f"suspended by {rel.id}"
        return "not in force"

    def _basis(
        self,
        entries: Sequence[_Entry],
        at: datetime,
        by_target: Dict[str, List[_Entry]],
        memo: Dict[str, bool],
    ) -> Tuple[Basis, ...]:
        out: List[Basis] = []
        for entry in sorted(entries, key=lambda e: (instant_key(e.effective), e.id, e.origin)):
            d = entry.directive
            active = self._in_force(entry, at, by_target, memo, frozenset())
            horizon: Optional[datetime] = None
            note = ""
            if d.kind in ("preserve", "extend"):
                horizon, drivers = self._horizon(entry, at, by_target, memo)
                if drivers:
                    note = "renewed by " + ", ".join(drivers)
            if d.kind == "extend" and not note:
                note = f"extends {d.target}"
            if d.kind == "release":
                note = f"releases {d.target}"
            if active:
                verdict = "binding"
            elif d.kind == "release":
                verdict = "ineffective_release"
            elif self._expired(entry, at):
                verdict = "expired"
            else:
                verdict = "suspended"
            out.append(
                Basis(
                    directive_id=d.directive_id,
                    kind=d.kind,
                    origin=entry.origin,
                    source_item=d.source_item,
                    effective_at=entry.effective,
                    available_at=entry.available,
                    inherited_at=entry.inherited_at,
                    hold_horizon=horizon,
                    active=active,
                    verdict=verdict,
                    basis_note=note,
                )
            )
        return tuple(out)

    def _expired(self, entry: _Entry, at: datetime) -> bool:
        expiry = entry.directive.expiry_instant()
        if expiry is not None and at >= expiry:
            return True
        if entry.kind in ("preserve", "extend"):
            end = self._spec_end(entry.directive)
            if end is not None and at >= end:
                return True
        return False

    def _with_recompute_flag(self, verdict: Verdict) -> Verdict:
        try:
            ok = self.assert_recomputable(verdict.item_id, verdict.observation)
        except EvaluationError:
            ok = False
        return Verdict(
            item_id=verdict.item_id,
            observation=verdict.observation,
            status=verdict.status,
            earliest_transfer=verdict.earliest_transfer,
            obstructions=verdict.obstructions,
            basis=verdict.basis,
            releases=verdict.releases,
            undetermined_reasons=verdict.undetermined_reasons,
            recomputable=ok,
        )


# ---------------------------------------------------------------------------
# Module helpers
# ---------------------------------------------------------------------------


def cut_corpus(corpus: Corpus, cutoff: datetime) -> Corpus:
    """A corpus containing only facts actionable by ``cutoff``.

    Actionability is resolved per directive in its issuer's zone (and by its
    receipt), so the cut is reproducible on any machine and at any later date.

    The reduction is a fixpoint: dropping a directive (because it is not yet
    actionable, or because the item it refers to does not exist yet) can orphan
    another directive that targets it, which must then be dropped too.  Iterate
    until nothing changes so the replay corpus stays internally consistent.
    """
    cut = canonical(cutoff)
    docs = {
        item_id: doc
        for item_id, doc in corpus.documents.items()
        if doc.copy_established_at is None or canonical(doc.copy_established_at) <= cut
    }
    kept = {d.directive_id: d for d in corpus.all_directives() if availability(corpus, d) <= cut}
    while True:
        drop = set()
        for did, d in kept.items():
            if d.source_item not in docs or (d.accessor is not None and d.accessor not in docs):
                drop.add(did)
            elif d.target is not None and d.target not in kept:
                drop.add(did)
        if not drop:
            break
        for did in drop:
            kept.pop(did, None)
    return Corpus(docs, corpus.institutions, list(kept.values()), strict=False)


def availability(corpus: Corpus, directive: Directive) -> datetime:
    """Instant at which ``directive`` becomes actionable (see module docstring)."""
    effective = directive.effective_instant(corpus.zone_for(directive))
    if directive.received_at is None:
        return effective
    return max(effective, canonical(directive.received_at))
