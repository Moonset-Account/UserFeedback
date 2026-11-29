"""Local, offline review of date candidates behind a published archive index.

Threat being reviewed
---------------------
A paper archive's electronic index may only show the sealed period to the
*quarter*, and may publish ranges, relative-order statements and "same business
day" joins.  Each statement alone is coarse, but a cross-table join can collapse
several days onto one, disclosing an exact day.

The module answers, using only locally supplied data:

* what dates each index item can still take *before* a proposed item is added;
* what dates remain *after* the proposed item is added;
* which archives are narrowed to a single business day for the first time;
* for each such archive, an inclusion-minimal set of published + proposed
  index items that is *necessary*: drop any one of them and the day is no
  longer uniquely determined;
* whether the joint system is unsatisfiable at all.

No clock, network or filesystem is touched.  The calculation calendar is always
supplied by the caller.
"""

from __future__ import annotations

import bisect
import datetime as _dt
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

Date = _dt.date

WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class IndexGuardError(Exception):
    """Base error raised by the reviewer."""


class CalendarError(IndexGuardError):
    """The supplied calculation calendar is not usable offline."""


class BadConstraintError(IndexGuardError, ValueError):
    """A constraint or item is malformed."""


def _as_date(value: object, what: str = "date") -> Date:
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    raise IndexGuardError(f"{what} must be a datetime.date, got {type(value).__name__}")


def _iso(d: Date) -> str:
    return d.isoformat()


# ---------------------------------------------------------------------------
# Calculation calendar
# ---------------------------------------------------------------------------


class BusinessCalendar:
    """A caller-supplied calculation calendar of business days.

    Business days are ordered; the order is what relative constraints use.
    The calendar may deliberately include adjusted rest days worked as normal
    days (e.g. a Saturday), which are ordinary members here.  The calendar only
    numbers days -- items decide which days they can take.
    """

    def __init__(self, business_days: Iterable[Date]):
        days = tuple(sorted({_as_date(d, "business day") for d in business_days}))
        if not days:
            raise CalendarError("the calculation calendar has no business days")
        self._days: Tuple[Date, ...] = days
        self._index: Dict[Date, int] = {d: i for i, d in enumerate(days)}

    # -- constructors ------------------------------------------------------
    @classmethod
    def all_days(cls, start: Date, end: Date) -> "BusinessCalendar":
        start, end = _as_date(start, "start"), _as_date(end, "end")
        if end < start:
            raise CalendarError(f"end {end} is before start {start}")
        return cls(start + _dt.timedelta(days=i) for i in range((end - start).days + 1))

    @classmethod
    def weekdays(cls, start: Date, end: Date, *extra_working_days: Date) -> "BusinessCalendar":
        """Monday-Friday in ``[start, end]`` plus adjusted working days.

        ``extra_working_days`` are dates that fall on a weekend but were worked
        as normal (``调休`` working days); they become ordinary business days.
        """
        start, end = _as_date(start, "start"), _as_date(end, "end")
        if end < start:
            raise CalendarError(f"end {end} is before start {start}")
        out: List[Date] = []
        d = start
        while d <= end:
            if d.weekday() < 5:
                out.append(d)
            d += _dt.timedelta(days=1)
        out.extend(_as_date(d, "extra working day") for d in extra_working_days)
        return cls(out)

    @classmethod
    def from_mapping(cls, spec: Mapping[str, Sequence[str]]) -> "BusinessCalendar":
        """Build from ``{"regular": [...ISO...], "extra_working_days": [...]}``."""
        if not isinstance(spec, Mapping):
            raise CalendarError("calendar spec must be a mapping")
        ordered: List[Date] = []
        for key in ("regular", "extra_working_days"):
            for iso in spec.get(key) or []:
                ordered.append(_as_date(_dt.date.fromisoformat(iso), key))
        return cls(ordered)

    # -- queries -----------------------------------------------------------
    @property
    def days(self) -> Tuple[Date, ...]:
        return self._days

    @property
    def span(self) -> Tuple[Date, Date]:
        return self._days[0], self._days[-1]

    def __contains__(self, d: object) -> bool:
        return isinstance(d, _dt.date) and d in self._index

    def __len__(self) -> int:
        return len(self._days)

    def index_of(self, d: Date) -> int:
        d = _as_date(d)
        try:
            return self._index[d]
        except KeyError:
            raise CalendarError(f"{d} is not a business day of this calendar") from None

    def date_at(self, index: int) -> Date:
        return self._days[index]

    def next_business(self, d: Date, n: int = 0) -> Date:
        """The ``n``-th business day at or after ``d``; negative ``n`` goes back."""
        d = _as_date(d)
        i = bisect.bisect_left(self._days, d) + n
        if not 0 <= i < len(self._days):
            raise CalendarError(f"step {n} from {d} leaves the calendar")
        return self._days[i]


# ---------------------------------------------------------------------------
# Date-set sources: one published statement each
# ---------------------------------------------------------------------------


class Source:
    """A published statement about which days an item may fall on."""

    def accepts(self, d: Date) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def describe(self) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.describe()})"


class Days(Source):
    """An explicit list of days retained by one source."""

    def __init__(self, dates: Iterable[Date]):
        self._dates: FrozenSet[Date] = frozenset(_as_date(d, "day") for d in dates)

    def accepts(self, d: Date) -> bool:
        return d in self._dates

    def describe(self) -> str:
        return "days=" + ",".join(_iso(d) for d in sorted(self._dates))


class Between(Source):
    """A published date range, both ends inclusive."""

    def __init__(self, start: Date, end: Date):
        self.start, self.end = _as_date(start, "start"), _as_date(end, "end")
        if self.end < self.start:
            raise BadConstraintError(f"range end {self.end} is before start {self.start}")

    def accepts(self, d: Date) -> bool:
        return self.start <= d <= self.end

    def describe(self) -> str:
        return f"{_iso(self.start)}..{_iso(self.end)}"


class Weekdays(Source):
    """A published statement that only names weekdays (broad)."""

    def __init__(self, *weekdays: int):
        ws = frozenset(int(w) for w in weekdays)
        if not ws or not all(0 <= w <= 6 for w in ws):
            raise BadConstraintError("weekdays must be a non-empty subset of 0..6")
        self.weekdays = ws

    def accepts(self, d: Date) -> bool:
        return d.weekday() in self.weekdays

    def describe(self) -> str:
        return "weekdays=" + ",".join(WEEKDAY_NAMES[w] for w in sorted(self.weekdays))


class Months(Source):
    """A sealed period shown only to whole calendar months (e.g. a quarter)."""

    def __init__(self, year: int, months: Iterable[int]):
        year = int(year)
        ms = frozenset(int(m) for m in months)
        if not ms or not all(1 <= m <= 12 for m in ms):
            raise BadConstraintError("months must be a non-empty subset of 1..12")
        self.year, self.months = year, ms

    @classmethod
    def quarter(cls, year: int, quarter: int) -> "Months":
        quarter = int(quarter)
        if not 1 <= quarter <= 4:
            raise BadConstraintError("quarter must be 1..4")
        return cls(year, range(3 * quarter - 2, 3 * quarter + 1))

    def accepts(self, d: Date) -> bool:
        return d.year == self.year and d.month in self.months

    def describe(self) -> str:
        return f"{self.year}:" + ",".join(f"{m:02d}" for m in sorted(self.months))


# ---------------------------------------------------------------------------
# Items, links and relative-order constraints
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Item:
    """One index entry.  Its day candidates are the business days accepted by
    *every* source it carries (sources are conjunctive)."""

    item_id: str
    sources: Tuple[Source, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "item_id", str(self.item_id))
        if not self.item_id:
            raise BadConstraintError("an item needs an id")
        object.__setattr__(self, "sources", tuple(self.sources))

    def accepts(self, d: Date) -> bool:
        return all(src.accepts(d) for src in self.sources)

    def refine(self, other: "Item") -> "Item":
        """Conjoin another publication of the same entry (same item id)."""
        if self.item_id != other.item_id:
            raise BadConstraintError(
                f"cannot refine {self.item_id!r} with {other.item_id!r}"
            )
        return Item(self.item_id, self.sources + other.sources)

    def __and__(self, other: "Item") -> "Item":
        return self.refine(other)

    def domain(self, calendar: BusinessCalendar) -> Tuple[int, ...]:
        if not self.sources:
            return tuple(range(len(calendar)))
        return tuple(i for i, d in enumerate(calendar.days) if self.accepts(d))


@dataclass(frozen=True)
class Link:
    """Two or more items must fall on the same business day (same-day join)."""

    item_ids: Tuple[str, ...]

    def __init__(self, *item_ids: str):
        ids = tuple(str(x) for x in item_ids)
        if len(set(ids)) < 2:
            raise BadConstraintError("a link needs at least two distinct items")
        object.__setattr__(self, "item_ids", ids)


@dataclass(frozen=True)
class Order:
    """``first`` falls on a strictly earlier business day than ``second``."""

    first: str
    second: str

    def __init__(self, first: str, second: str):
        first, second = str(first), str(second)
        if first == second:
            raise BadConstraintError("an item cannot be strictly before itself")
        object.__setattr__(self, "first", first)
        object.__setattr__(self, "second", second)


@dataclass(frozen=True)
class Schema:
    """A set of index items evaluated together (one cross-table review).

    Links/orders that name an item outside the schema are ignored, which lets a
    subset of a schema be evaluated on its own.
    """

    name: str
    items: Tuple[Item, ...] = ()
    links: Tuple[Link, ...] = ()
    orders: Tuple[Order, ...] = ()

    def __post_init__(self) -> None:
        if not self.name:
            raise BadConstraintError("a schema needs a name")
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "links", tuple(self.links))
        object.__setattr__(self, "orders", tuple(self.orders))
        ids = self.ids()
        if len(ids) != len(set(ids)):
            raise BadConstraintError("duplicate item id in schema")

    def ids(self) -> Tuple[str, ...]:
        return tuple(item.item_id for item in self.items)

    def by_id(self, item_id: str) -> Item:
        for item in self.items:
            if item.item_id == item_id:
                return item
        raise KeyError(item_id)

    def subset(self, item_ids: Iterable[str]) -> "Schema":
        keep = set(item_ids)
        return Schema(
            f"{self.name}[:{','.join(sorted(keep))}]",
            tuple(i for i in self.items if i.item_id in keep),
            tuple(link for link in self.links if set(link.item_ids) <= keep),
            tuple(o for o in self.orders if o.first in keep and o.second in keep),
        )

    def with_items(self, other: "Schema") -> "Schema":
        """Overlay another schema onto this one.

        A proposed schema may *refine* an already published item (same id, more
        sources) or add new ones.  For a shared id both publications constrain
        the same entry, so their sources are conjoined; links and orders from
        both sides are kept.
        """
        merged: "Dict[str, Item]" = {i.item_id: i for i in self.items}
        for item in other.items:
            if item.item_id in merged:
                merged[item.item_id] = merged[item.item_id].refine(item)
            else:
                merged[item.item_id] = item
        return Schema(
            f"{self.name}+{other.name}",
            tuple(merged[k] for k in sorted(merged)),
            self.links + other.links,
            self.orders + other.orders,
        )


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Group:
    """An equivalence class of items joined onto one business day."""

    root: str
    item_ids: Tuple[str, ...]
    domain_size: int
    candidates: Tuple[Date, ...]

    @property
    def unique(self) -> bool:
        return len(self.candidates) == 1


@dataclass(frozen=True)
class ItemEvaluation:
    item_id: str
    role: str  # "published" | "proposed"
    candidates: Tuple[Date, ...]

    @property
    def count(self) -> int:
        return len(self.candidates)

    @property
    def unique(self) -> bool:
        return len(self.candidates) == 1

    @property
    def day(self) -> Optional[Date]:
        return self.candidates[0] if self.unique else None


@dataclass(frozen=True)
class Evaluation:
    schema_name: str
    satisfiable: bool
    items: Mapping[str, ItemEvaluation]
    groups: Tuple[Group, ...] = ()
    reason: Optional[str] = None

    def item(self, item_id: str) -> ItemEvaluation:
        return self.items[item_id]

    def unique_items(self) -> Tuple[str, ...]:
        return tuple(i for i, ev in self.items.items() if ev.unique)

    def unsatisfiable_note(self) -> Optional[str]:
        if self.satisfiable:
            return None
        return f"schema {self.schema_name!r} is unsatisfiable: {self.reason}"


class _UnionFind:
    def __init__(self, ids: Iterable[str]):
        self.parent = {i: i for i in ids}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _solve(
    domains: Dict[str, Tuple[int, ...]],
    edges: Tuple[Tuple[str, str], ...],
    fixed: Optional[Mapping[str, int]] = None,
) -> Optional[Dict[str, int]]:
    """Find one assignment with ``x_u < x_v`` for every edge, or return None.

    Only strict order constraints exist, so the earliest feasible value in
    topological order is always optimal: choosing a smaller value never hurts a
    successor.  Cyclic order constraints are unsatisfiable.
    """
    fixed = dict(fixed or {})
    nodes = list(domains)
    indeg = {n: 0 for n in nodes}
    succ: Dict[str, List[str]] = {n: [] for n in nodes}
    for u, v in edges:
        if u not in domains or v not in domains:
            continue
        indeg[v] += 1
        succ[u].append(v)

    ready = [n for n in nodes if indeg[n] == 0]
    order: List[str] = []
    while ready:
        n = ready.pop()
        order.append(n)
        for v in succ[n]:
            indeg[v] -= 1
            if indeg[v] == 0:
                ready.append(v)
    if len(order) != len(nodes):
        return None  # cycle

    assignment: Dict[str, int] = {}
    for n in order:
        lower = -1
        for u, v in edges:
            if v == n and u in assignment:
                lower = max(lower, assignment[u])
        if n in fixed:
            value = fixed[n]
            if value not in domains[n] or value <= lower:
                return None
            assignment[n] = value
        else:
            domain = domains[n]
            pos = bisect.bisect_right(domain, lower)
            if pos >= len(domain):
                return None
            assignment[n] = domain[pos]
    return assignment


def _projection(
    root: str,
    domains: Dict[str, Tuple[int, ...]],
    edges: Tuple[Tuple[str, str], ...],
) -> Tuple[int, ...]:
    return tuple(v for v in domains[root] if _solve(domains, edges, {root: v}) is not None)


def evaluate(
    schema: Schema,
    calendar: BusinessCalendar,
    roles: Optional[Mapping[str, str]] = None,
) -> Evaluation:
    """Evaluate one schema against a calculation calendar.

    ``roles`` labels each item, e.g. ``"published"`` vs ``"proposed"``; it has
    no effect on the date computation.
    """
    roles = dict(roles or {})
    ids = schema.ids()
    domain_of: Dict[str, Tuple[int, ...]] = {
        item.item_id: item.domain(calendar) for item in schema.items
    }

    uf = _UnionFind(ids)
    for link in schema.links:
        present = [i for i in link.item_ids if i in domain_of]
        for other in present[1:]:
            uf.union(present[0], other)

    members: Dict[str, List[str]] = {}
    for i in ids:
        members.setdefault(uf.find(i), []).append(i)

    group_domain: Dict[str, Tuple[int, ...]] = {}
    for root, group_ids in members.items():
        common: Optional[set] = None
        for i in group_ids:
            s = set(domain_of[i])
            common = s if common is None else common & s
        group_domain[root] = tuple(sorted(common or ()))

    edges: List[Tuple[str, str]] = []
    for o in schema.orders:
        if o.first not in domain_of or o.second not in domain_of:
            continue
        ra, rb = uf.find(o.first), uf.find(o.second)
        if ra == rb:
            return Evaluation(
                schema.name,
                False,
                {i: ItemEvaluation(i, roles.get(i, "published"), ()) for i in ids},
                reason=f"order {o.first!r} < {o.second!r} joins the same business day",
            )
        edges.append((ra, rb))
    edge_tuple = tuple(dict.fromkeys(edges))

    empty = [root for root, dom in group_domain.items() if not dom]
    if empty:
        bad = sorted(i for root in empty for i in members[root])
        return Evaluation(
            schema.name,
            False,
            {i: ItemEvaluation(i, roles.get(i, "published"), ()) for i in ids},
            reason=f"no business day is left for {bad}",
        )

    if _solve(group_domain, edge_tuple) is None:
        return Evaluation(
            schema.name,
            False,
            {i: ItemEvaluation(i, roles.get(i, "published"), ()) for i in ids},
            reason="relative-order constraints cannot be satisfied together",
        )

    projections = {root: _projection(root, group_domain, edge_tuple) for root in members}

    groups: List[Group] = []
    items: Dict[str, ItemEvaluation] = {}
    for root, group_ids in members.items():
        candidates = tuple(calendar.date_at(i) for i in projections[root])
        groups.append(Group(root, tuple(sorted(group_ids)), len(group_domain[root]), candidates))
        for i in group_ids:
            items[i] = ItemEvaluation(i, roles.get(i, "published"), candidates)

    return Evaluation(schema.name, True, items, tuple(groups))


# ---------------------------------------------------------------------------
# Minimal critical set
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RemovalCheck:
    item_id: str
    still_unique: bool
    candidate_count: Optional[int]
    note: str


@dataclass(frozen=True)
class CriticalSet:
    """An inclusion-minimal set of items that pins ``target_id`` to one day.

    ``verified`` is True only when the final set was re-checked and dropping any
    single member (other than the target itself) stopped the target from being
    uniquely determined.
    """

    target_id: str
    item_ids: Tuple[str, ...]
    published_ids: Tuple[str, ...]
    proposed_ids: Tuple[str, ...]
    verified: bool
    removals: Tuple[RemovalCheck, ...]


def _target_unique(schema: Schema, calendar: BusinessCalendar, target_id: str) -> Tuple[bool, Optional[int], str]:
    ev = evaluate(schema, calendar)
    if not ev.satisfiable:
        return False, None, f"unsatisfiable: {ev.reason}"
    cands = ev.items[target_id].candidates
    return len(cands) == 1, len(cands), f"{len(cands)} candidate(s)"


def find_critical_set(
    schema: Schema,
    calendar: BusinessCalendar,
    target_id: str,
    published_ids: Iterable[str] = (),
) -> CriticalSet:
    """Greedy deletion to an inclusion-minimal supporting set for ``target_id``.

    The target is never dropped.  A set is accepted only after re-checking that
    removing any single remaining item makes the target no longer uniquely
    determined (an unsatisfiable remainder counts as "not determined").

    ``published_ids`` only labels members in the returned set; it does not
    affect the search.

    If the *whole* schema does not already pin ``target_id`` to one day, no
    subset can either; that is reported as ``verified=False`` with an empty
    set rather than pretending a support was found.
    """
    if target_id not in schema.ids():
        raise KeyError(target_id)
    pub = frozenset(published_ids)
    full_ok, _, full_note = _target_unique(schema, calendar, target_id)
    if not full_ok:
        return CriticalSet(target_id, (), (), (), False, (RemovalCheck(
            target_id, False, None, f"whole schema does not determine the day: {full_note}"
        ),))
    keep = set(schema.ids())
    others = [i for i in schema.ids() if i != target_id]
    changed = True
    while changed:
        changed = False
        for i in others:
            if i not in keep:
                continue
            trial = schema.subset(keep - {i})
            ok, _, _ = _target_unique(trial, calendar, target_id)
            if ok:
                keep.discard(i)
                changed = True

    final = schema.subset(keep)
    removals: List[RemovalCheck] = []
    verified = True
    for i in sorted(keep):
        if i == target_id:
            removals.append(RemovalCheck(i, False, None, "target item removed"))
            continue
        ok, count, note = _target_unique(final.subset(keep - {i}), calendar, target_id)
        removals.append(RemovalCheck(i, ok, count, note))
        if ok:
            verified = False
    ordered = tuple(sorted(keep))
    return CriticalSet(
        target_id,
        ordered,
        tuple(i for i in ordered if i in pub),
        tuple(i for i in ordered if i not in pub),
        verified,
        tuple(removals),
    )


# ---------------------------------------------------------------------------
# Review
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NewlyUnique:
    item_id: str
    role: str
    before_candidates: Optional[Tuple[Date, ...]]
    after_candidate: Date

    @property
    def before_count(self) -> Optional[int]:
        return None if self.before_candidates is None else len(self.before_candidates)


@dataclass(frozen=True)
class ReviewReport:
    calendar_span: Tuple[Date, Date]
    before: Evaluation
    after: Evaluation
    newly_unique: Tuple[NewlyUnique, ...]
    critical_sets: Mapping[str, CriticalSet]
    notes: Tuple[str, ...] = ()

    @property
    def both_satisfiable(self) -> bool:
        return self.before.satisfiable and self.after.satisfiable

    def unsat_notes(self) -> Tuple[str, ...]:
        out = []
        for ev in (self.before, self.after):
            note = ev.unsatisfiable_note()
            if note:
                out.append(note)
        return tuple(out)

    def to_dict(self) -> dict:
        def ev_dict(ev: Evaluation) -> dict:
            return {
                "schema": ev.schema_name,
                "satisfiable": ev.satisfiable,
                "reason": ev.reason,
                "items": {
                    i: {
                        "role": d.role,
                        "count": d.count,
                        "unique": d.unique,
                        "candidates": [_iso(x) for x in d.candidates],
                    }
                    for i, d in ev.items.items()
                },
            }

        return {
            "calendar_span": [_iso(self.calendar_span[0]), _iso(self.calendar_span[1])],
            "before": ev_dict(self.before),
            "after": ev_dict(self.after),
            "newly_unique": [
                {
                    "item_id": n.item_id,
                    "role": n.role,
                    "before_count": n.before_count,
                    "before_candidates": None
                    if n.before_candidates is None
                    else [_iso(x) for x in n.before_candidates],
                    "after_candidate": _iso(n.after_candidate),
                }
                for n in self.newly_unique
            ],
            "critical_sets": {
                k: {
                    "item_ids": list(v.item_ids),
                    "published_ids": list(v.published_ids),
                    "proposed_ids": list(v.proposed_ids),
                    "verified": v.verified,
                    "removals": [
                        {
                            "item_id": r.item_id,
                            "still_unique": r.still_unique,
                            "candidate_count": r.candidate_count,
                            "note": r.note,
                        }
                        for r in v.removals
                    ],
                }
                for k, v in self.critical_sets.items()
            },
            "notes": list(self.notes),
            "unsatisfiable": list(self.unsat_notes()),
        }


def review(
    published: Schema,
    proposed: Optional[Schema],
    calendar: BusinessCalendar,
) -> ReviewReport:
    """Compare candidates before and after adding a proposed index schema."""
    published_ids = frozenset(published.ids())
    roles = {i: "published" for i in published_ids}
    for i in (proposed.ids() if proposed is not None else ()):
        roles[i] = "proposed"

    before = evaluate(published, calendar, roles)
    combined = published.with_items(proposed) if proposed is not None else published
    after = evaluate(combined, calendar, roles)

    notes: List[str] = []
    newly: List[NewlyUnique] = []
    critical: Dict[str, CriticalSet] = {}

    if not after.satisfiable:
        notes.append("the combined system has no solution; no day is determined")
    elif not before.satisfiable:
        # A conjunction cannot repair an unsatisfiable system.
        notes.append("the published system was already unsatisfiable")
    else:
        for item in combined.items:
            iid = item.item_id
            after_ev = after.items[iid]
            if not after_ev.unique:
                continue
            before_ev = before.items.get(iid)
            if before_ev is not None and before_ev.unique:
                continue
            newly.append(
                NewlyUnique(
                    iid,
                    roles[iid],
                    None if before_ev is None else before_ev.candidates,
                    after_ev.candidates[0],
                )
            )
        for n in newly:
            critical[n.item_id] = find_critical_set(
                combined, calendar, n.item_id, published_ids
            )
            if not critical[n.item_id].verified:
                notes.append(f"critical set for {n.item_id!r} could not be fully verified")

    return ReviewReport(
        calendar_span=calendar.span,
        before=before,
        after=after,
        newly_unique=tuple(newly),
        critical_sets=critical,
        notes=tuple(notes),
    )
