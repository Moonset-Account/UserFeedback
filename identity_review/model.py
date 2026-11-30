"""Data model for the identity review desk.

The desk receives field observations from three kinds of sources:

* ``MANUAL``  - a human operator typed the fields in (人工录入);
* ``SCAN``    - a document scanner extracted the fields (证件扫描);
* ``ISSUER``  - the issuing authority has signed / attested the fields (发证方签认).

A single physical record can carry only a subset of fields.  Fields from two
records that merely share a name are *not* assumed to belong to the same person;
see :mod:`identity_review.engine` for how observations are grouped and why a
"complete looking" document is never assembled across records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class Source(str, Enum):
    """Where a field observation came from."""

    MANUAL = "manual"
    SCAN = "scan"
    ISSUER = "issuer"


class Status(str, Enum):
    """Outcome of reviewing one candidate subject."""

    CONFIRMED = "confirmed"
    PENDING = "pending"


@dataclass(frozen=True)
class Record:
    """One record as it arrived at the desk.

    ``fields`` maps a canonical field name to the raw value.  Recognised fields
    are ``name``, ``certificate_id`` and ``birthday``; any other field is kept as
    an auxiliary observation.

    ``markers`` holds rule-table tokens attached to this record.  The token
    configured as ``day_month_swap_marker`` makes a numeric birthday ambiguous
    between ``DD/MM/YYYY`` and ``MM/DD/YYYY``; the engine then generates both
    readings as match candidates.
    """

    record_id: str
    source: Source
    fields: Mapping[str, str]
    markers: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", Source(self.source))
        object.__setattr__(self, "markers", frozenset(self.markers))
        object.__setattr__(self, "fields", dict(self.fields))


@dataclass(frozen=True)
class ManualCorrection:
    """A human correction aimed at one *designated* field of one record.

    Only ``fields[designated_field]`` is ever applied.  Extra keys in ``fields``
    are deliberately ignored: a manual correction may not silently replace any
    field other than the one it names (人工更正只可替代被指定的字段).
    """

    correction_id: str
    target_record_id: str
    designated_field: str
    fields: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", dict(self.fields))


@dataclass(frozen=True)
class Provenance:
    """Where one resolved field value came from."""

    record_id: str
    source: Source
    raw_value: str
    correction_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "record_id": self.record_id,
            "source": self.source.value,
            "raw_value": self.raw_value,
        }
        if self.correction_id is not None:
            out["correction_id"] = self.correction_id
        return out


@dataclass(frozen=True)
class Observation:
    """A single normalised field observation, kept for audit."""

    record_id: str
    source: Source
    field: str
    raw_value: str
    resolved_value: str | None
    correction_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "record_id": self.record_id,
            "source": self.source.value,
            "field": self.field,
            "raw_value": self.raw_value,
            "resolved_value": self.resolved_value,
        }
        if self.correction_id is not None:
            out["correction_id"] = self.correction_id
        return out


@dataclass
class Subject:
    """One reviewed identity object.

    ``resolved_fields`` only contains values that may legitimately be shown
    together.  In particular the certificate number and the birthday are never
    both present unless a *single* record carries both, and a subject is only
    ``CONFIRMED`` when a single issuer record carries both.
    """

    identity_key: str
    status: Status
    name: str | None
    resolved_fields: dict[str, str]
    provenance: dict[str, Provenance]
    record_ids: tuple[str, ...]
    sources: tuple[Source, ...]
    spelling_variants: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    review_reasons: tuple[str, ...]
    blocked_fields: tuple[str, ...]
    conflicts: dict[str, tuple[str, ...]]
    document_complete: bool
    ambiguous_birthdays: tuple[str, ...] = ()
    observations: tuple[Observation, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity_key": self.identity_key,
            "status": self.status.value,
            "name": self.name,
            "resolved_fields": dict(self.resolved_fields),
            "provenance": {k: v.to_dict() for k, v in self.provenance.items()},
            "record_ids": list(self.record_ids),
            "sources": [s.value for s in self.sources],
            "spelling_variants": list(self.spelling_variants),
            "missing_evidence": list(self.missing_evidence),
            "review_reasons": list(self.review_reasons),
            "blocked_fields": list(self.blocked_fields),
            "conflicts": {k: list(v) for k, v in self.conflicts.items()},
            "document_complete": self.document_complete,
            "ambiguous_birthdays": list(self.ambiguous_birthdays),
            "observations": [o.to_dict() for o in self.observations],
        }


@dataclass
class ReviewResult:
    """Result of one review pass."""

    confirmed: tuple[Subject, ...]
    pending: tuple[Subject, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    def all_subjects(self) -> tuple[Subject, ...]:
        return tuple(self.confirmed) + tuple(self.pending)

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmed": [s.to_dict() for s in self.confirmed],
            "pending": [s.to_dict() for s in self.pending],
            "notes": list(self.notes),
        }
