"""Value objects: directives, documents, institutions and the evidence corpus.

Design notes that matter for correctness
----------------------------------------
The spec stresses that **issuance order and receipt order may differ**.  We
therefore keep two independent clocks on every notice — with their own
timezones — and never collapse them:

``effective_at``
    When the institution's order takes legal effect.  Expressed as:

    * an aware ``datetime`` — an instant, always interpreted in the issuing
      institution's zone for calendar purposes; or
    * a ``date`` — a *civil date* in the issuing institution's zone
      ("effective on 2026-01-10"), reinterpreted as 00:00 local on that date.
      Reinterpreted from the zone name at evaluation time, so a replay months
      later sees the same instant even across a DST change.

``received_at``
    When *this* recipient actually received the notice, in the recipient's own
    timezone.  This is the lexicon's "实收时间"; it may be days later than
    ``effective_at`` (late receipt) or earlier (a notice that reached us before
    it formally took effect).  An accessor that *has not yet received* a notice
    cannot act on it, so receipt gates the accessor's view.

``accessor``
    Which item's view the notice binds.  ``None`` means the notice is written
    on the item itself (its own lineage facts).  A non-``None`` value means it
    was explicitly designated to *override a copy* and only binds that copy —
    it does not bind the original or any sibling.

``issued_index``
    Position in the issuer's issuance series.  Kept so that "we received it
    late / out of order" can be reported against "it was issued third", without
    letting either order silently override the other.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Mapping, Optional

from .calendar import Calendar
from .errors import DataError, InputError, LineageError
from .timeutil import canonical, instant_key, parse_instant, resolve_zone
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _normalise_effective(value, field_name: str):
    """Return either an aware datetime (instant) or a plain ``date`` (civil)."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    # A bare ISO date string ("2026-01-02") is a civil effective date in the
    # issuer's zone, not a naive instant.
    if isinstance(value, str) and _DATE_ONLY.fullmatch(value.strip()):
        return date.fromisoformat(value.strip())
    parsed = parse_instant(value, field_name)
    if parsed is None:
        raise InputError("missing_effective", f"{field_name}: effective_at is required")
    return canonical(parsed)


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    if isinstance(value, date):
        return value
    return value


# ---------------------------------------------------------------------------
# Directives
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Directive:
    """A single institutional instruction about one item's preservation.

    ``kind`` is one of ``preserve`` / ``extend`` / ``release``.  ``extend`` and
    ``release`` carry a ``target`` naming the directive they act on.
    ``preserve`` and ``extend`` carry the preservation parameters that apply
    while they are in force:

    * ``hold_through`` – a local civil ``date`` floor (issuer zone): the item may
      not be moved before the end of that local day;
    * ``hold_until`` – an absolute ceiling (aware instant); or
    * neither – an open-ended hold (the default: preserved indefinitely).

    Directives are *facts*.  Whether one is valid, expired, or superseded is a
    function of the observation time and is decided by :class:`engine.Engine`,
    never stored here.
    """

    directive_id: str
    kind: str
    source_item: str
    accessor: Optional[str] = None
    target: Optional[str] = None
    effective_at: object = None  # datetime | date
    received_at: Optional[datetime] = None
    expiry_at: Optional[datetime] = None
    hold_through: Optional[date] = None
    hold_until: Optional[datetime] = None
    issuer: Optional[str] = None
    issued_index: int = 0
    note: str = ""

    ALLOWED_KINDS = ("preserve", "extend", "release")

    def __post_init__(self) -> None:
        if not isinstance(self.directive_id, str) or not self.directive_id:
            raise DataError("bad_directive", "directive_id is required")
        if self.kind not in self.ALLOWED_KINDS:
            raise DataError(
                "bad_kind", f"directive {self.directive_id!r}: kind must be one of {self.ALLOWED_KINDS}"
            )
        if not self.source_item:
            raise DataError("bad_directive", f"directive {self.directive_id!r}: source_item is required")

        object.__setattr__(
            self, "effective_at", _normalise_effective(self.effective_at, f"{self.directive_id}.effective_at")
        )
        object.__setattr__(self, "received_at", parse_instant(self.received_at, f"{self.directive_id}.received_at"))
        object.__setattr__(self, "expiry_at", parse_instant(self.expiry_at, f"{self.directive_id}.expiry_at"))
        object.__setattr__(self, "hold_until", parse_instant(self.hold_until, f"{self.directive_id}.hold_until"))
        if self.hold_through is not None:
            object.__setattr__(self, "hold_through", _as_date(self.hold_through))

        if self.kind in ("extend", "release") and not self.target:
            raise DataError(
                "missing_target", f"directive {self.directive_id!r}: {self.kind} must name a target directive"
            )
        if self.kind == "preserve" and self.target is not None:
            raise DataError(
                "preserve_has_target",
                f"directive {self.directive_id!r}: a preserve directive does not target another directive",
            )
        if self.kind == "release" and (self.hold_through is not None or self.hold_until is not None):
            raise DataError(
                "release_has_hold",
                f"directive {self.directive_id!r}: a release cannot carry preservation bounds",
            )

    # -- derived -------------------------------------------------------------
    @property
    def is_civil_effective(self) -> bool:
        return not isinstance(self.effective_at, datetime)

    def effective_instant(self, issuer_zone) -> datetime:
        """Effective instant in UTC, resolving civil dates in ``issuer_zone``."""
        if isinstance(self.effective_at, datetime):
            return canonical(self.effective_at)
        return canonical(datetime.combine(self.effective_at, datetime.min.time(), tzinfo=issuer_zone))

    def expiry_instant(self) -> Optional[datetime]:
        return canonical(self.expiry_at) if self.expiry_at is not None else None

    def hold_until_instant(self) -> Optional[datetime]:
        return canonical(self.hold_until) if self.hold_until is not None else None

    def binds_item(self, item_id: str) -> bool:
        """Does this directive govern ``item_id`` directly (ignoring lineage)?"""
        if self.accessor is None:
            return self.source_item == item_id
        return self.accessor == item_id


# ---------------------------------------------------------------------------
# Documents & institutions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    """An evidentiary item in a copy lineage.

    ``copied_from`` names the item this one is a copy of.  A copy inherits the
    directives attached to its original **as they stood when the copy was
    created**; afterwards it tracks only revisions explicitly designated to
    override *this copy* (``Directive.accessor == self.item_id``).  "As they
    stood when the copy was created" is recomputed by source-time playback from
    the directives' own dates, never by copying mutable state.

    The *institution* named here is the authority for this item's timezone and
    working calendar.  A copy may live at a different institution than its
    original; that is the normal case for a cross-timezone lineage.
    """

    item_id: str
    institution: str
    copied_from: Optional[str] = None
    copy_established_at: Optional[datetime] = None
    label: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.item_id, str) or not self.item_id:
            raise DataError("bad_item", "item_id is required")
        if not self.institution:
            raise DataError("bad_item", f"item {self.item_id!r}: institution is required")
        if self.copied_from is not None:
            if not isinstance(self.copied_from, str) or not self.copied_from:
                raise DataError("bad_item", f"item {self.item_id!r}: copied_from must be an item id")
            if self.copied_from == self.item_id:
                raise DataError("bad_item", f"item {self.item_id!r}: cannot copy from itself")
        object.__setattr__(
            self,
            "copy_established_at",
            parse_instant(self.copy_established_at, f"{self.item_id}.copy_established_at"),
        )
        if self.copied_from is not None and self.copy_established_at is None:
            raise DataError(
                "missing_copy_time", f"item {self.item_id!r}: a copy needs copy_established_at"
            )


@dataclass(frozen=True)
class Institution:
    """A party that issues notices on its own clock and calendar."""

    institution_id: str
    tz: str
    calendar: Calendar
    label: str = ""

    def __post_init__(self) -> None:
        resolve_zone(self.tz)
        if self.calendar is None:
            raise DataError("missing_calendar", f"institution {self.institution_id!r}: calendar is required")


# ---------------------------------------------------------------------------
# The evidence corpus
# ---------------------------------------------------------------------------


class Corpus:
    """All items, institutions and directives known to the engine.

    The corpus is an append-only *fact store*.  It performs structural
    validation (lineage is a forest, references resolve, ids unique) up front so
    that evaluation never has to defend against a half-formed world.
    """

    def __init__(
        self,
        documents: Mapping[str, Document],
        institutions: Mapping[str, Institution],
        directives: Iterable[Directive] = (),
        *,
        strict: bool = True,
        check_targets: bool = True,
    ) -> None:
        self.documents = dict(documents)
        self.institutions = dict(institutions)
        self._directives: dict[str, Directive] = {}
        for d in directives:
            if d.directive_id in self._directives:
                raise DataError("duplicate_directive", f"duplicate directive id {d.directive_id!r}")
            self._directives[d.directive_id] = d
        self._by_source: dict[str, list] = {}
        self._by_bound_item: dict[str, list] = {}
        self._index_directives()
        if strict:
            self.validate(check_targets=check_targets)

    # -- construction helpers ------------------------------------------------
    @classmethod
    def from_records(
        cls,
        *,
        institutions: Iterable[Mapping] = (),
        documents: Iterable[Mapping] = (),
        directives: Iterable[Mapping] = (),
        strict: bool = True,
    ) -> "Corpus":
        """Build a corpus from plain dict records (e.g. loaded JSON)."""
        insts: dict[str, Institution] = {}
        for rec in institutions:
            if isinstance(rec, Institution):
                insts[rec.institution_id] = rec
                continue
            data = dict(rec)
            cal_data = dict(data.pop("calendar", None) or {})
            cal_id = cal_data.get("calendar_id", data.get("calendar_id", data["institution_id"]))
            cal_data.setdefault("calendar_id", cal_id)
            insts[data["institution_id"]] = Institution(
                institution_id=data["institution_id"],
                tz=data["tz"],
                calendar=Calendar(**cal_data),
                label=data.get("label", ""),
            )
        docs: dict[str, Document] = {}
        for rec in documents:
            if isinstance(rec, Document):
                docs[rec.item_id] = rec
                continue
            data = dict(rec)
            docs[data["item_id"]] = Document(
                item_id=data["item_id"],
                institution=data["institution"],
                copied_from=data.get("copied_from"),
                copy_established_at=data.get("copy_established_at"),
                label=data.get("label", ""),
            )
        dirs = [d if isinstance(d, Directive) else Directive(**d) for d in directives]
        return cls(docs, insts, dirs, strict=strict)

    # -- directive indexing --------------------------------------------------
    def _index_directives(self) -> None:
        self._by_source = {}
        self._by_bound_item = {}
        for d in self._directives.values():
            self._by_source.setdefault(d.source_item, []).append(d)
            bound = d.accessor if d.accessor is not None else d.source_item
            self._by_bound_item.setdefault(bound, []).append(d)
        for bucket in list(self._by_source.values()) + list(self._by_bound_item.values()):
            bucket.sort(key=lambda d: (d.issued_index, instant_key(self.directive_order_key(d))))

    @staticmethod
    def directive_order_key(directive: Directive):
        return directive.effective_at if isinstance(directive.effective_at, datetime) else None

    def directives_for_source(self, item_id: str):
        """Directives written on ``item_id`` itself (accessor is None)."""
        return [d for d in self._by_source.get(item_id, ()) if d.accessor is None]

    def directives_bound_to(self, item_id: str):
        """All directives whose accessor is ``item_id`` (written on it or overriding it)."""
        return list(self._by_bound_item.get(item_id, ()))

    def directive(self, directive_id: str) -> Optional[Directive]:
        return self._directives.get(directive_id)

    def all_directives(self):
        return list(self._directives.values())

    # -- validation ----------------------------------------------------------
    def validate(self, *, check_targets: bool = True) -> None:
        for doc in self.documents.values():
            if doc.institution not in self.institutions:
                raise DataError(
                    "unknown_institution",
                    f"item {doc.item_id!r}: institution {doc.institution!r} is not defined",
                )
        # Lineage references and acyclicity.
        for doc in self.documents.values():
            if doc.copied_from is not None and doc.copied_from not in self.documents:
                raise LineageError("unknown_parent", f"item {doc.item_id!r}: copied_from {doc.copied_from!r} not found")
            seen = {doc.item_id}
            cursor = doc
            while cursor.copied_from is not None:
                if cursor.copied_from in seen:
                    raise LineageError("lineage_cycle", f"lineage cycle involving {doc.item_id!r}")
                seen.add(cursor.copied_from)
                cursor = self.documents[cursor.copied_from]
        # A copy cannot be established before its parent existed.
        for doc in self.documents.values():
            if doc.copied_from is None:
                continue
            parent = self.documents[doc.copied_from]
            if parent.copy_established_at is not None and doc.copy_established_at < parent.copy_established_at:
                raise LineageError(
                    "copy_before_parent", f"item {doc.item_id!r}: established before its parent was"
                )
        for d in self._directives.values():
            if d.source_item not in self.documents:
                raise DataError(
                    "unknown_source", f"directive {d.directive_id!r}: source_item {d.source_item!r} unknown"
                )
            if d.accessor is not None:
                if d.accessor not in self.documents:
                    raise DataError(
                        "unknown_accessor", f"directive {d.directive_id!r}: accessor {d.accessor!r} unknown"
                    )
                if self.documents[d.accessor].copied_from is None:
                    raise DataError(
                        "accessor_not_copy",
                        f"directive {d.directive_id!r}: accessor {d.accessor!r} is not a copy, "
                        f"so it cannot receive an overriding directive",
                    )
                if not self.is_descendant(d.accessor, d.source_item) and d.accessor != d.source_item:
                    raise DataError(
                        "accessor_not_descendant",
                        f"directive {d.directive_id!r}: accessor {d.accessor!r} is not a copy of "
                        f"{d.source_item!r}",
                    )
            if d.issuer is not None and d.issuer not in self.institutions:
                raise DataError("unknown_issuer", f"directive {d.directive_id!r}: issuer {d.issuer!r} unknown")
            if check_targets and d.target is not None and d.target not in self._directives:
                raise DataError("unknown_target", f"directive {d.directive_id!r}: target {d.target!r} unknown")
            # Expiry must not precede effectiveness (needs the issuer zone for
            # civil-date effectiveness).
            if d.expiry_at is not None:
                eff = d.effective_instant(self.zone_for(d))
                if d.expiry_instant() < eff:
                    raise DataError(
                        "expiry_before_effective",
                        f"directive {d.directive_id!r}: expiry_at precedes effective_at",
                    )

    # -- lineage helpers -----------------------------------------------------
    def lineage_ancestors(self, item_id: str):
        """``[item_id, parent, grandparent, ...]`` nearest first."""
        chain = []
        cursor = self.documents[item_id]
        while True:
            chain.append(cursor.item_id)
            if cursor.copied_from is None:
                return chain
            cursor = self.documents[cursor.copied_from]

    def is_descendant(self, descendant: str, ancestor: str) -> bool:
        return ancestor in self.lineage_ancestors(descendant)

    def issuer_institution(self, directive: Directive) -> Institution:
        if directive.issuer is not None:
            return self.institutions[directive.issuer]
        return self.institutions[self.documents[directive.source_item].institution]

    def zone_for(self, directive: Directive):
        return resolve_zone(self.issuer_institution(directive).tz)

    def calendar_for(self, directive: Directive) -> Calendar:
        return self.issuer_institution(directive).calendar

    # -- mutation (append-only, playback-friendly) ---------------------------
    def append_directive(self, directive: Directive) -> None:
        if directive.directive_id in self._directives:
            raise DataError("duplicate_directive", f"duplicate directive id {directive.directive_id!r}")
        self._directives[directive.directive_id] = directive
        self._index_directives()

    def with_directives(self, directives: Iterable[Directive]) -> "Corpus":
        """Return a new corpus = this one plus ``directives`` (no mutation)."""
        extra = list(directives)
        merged = self.all_directives() + extra
        new = Corpus(self.documents, self.institutions, merged, strict=False)
        new.validate(check_targets=False)
        return new
