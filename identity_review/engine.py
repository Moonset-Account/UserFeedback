"""Identity review engine.

Design guarantees (see README for the rationale):

1.  Fields are never combined across records to manufacture a complete-looking
    document.  Certificate number and birthday are only reported together when a
    *single* record supplies both.
2.  An identity is confirmed only when a single ``ISSUER`` record natively
    attests both the certificate number and the birthday, the birthday is
    unambiguous, and no record contradicts the grouping.
3.  A manual correction may only replace the one field it designates.
4.  Old and new spellings that the rule table maps to the same canonical form
    collapse into one reported subject.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .model import (
    ManualCorrection,
    Observation,
    Provenance,
    Record,
    ReviewResult,
    Source,
    Status,
    Subject,
)
from .rules import (
    BIRTHDAY,
    CERTIFICATE_ID,
    NAME,
    Rules,
    birthday_candidates,
    load_rules,
    normalise_birthday,
    normalise_certificate,
    normalise_name,
)


@dataclass(frozen=True)
class CandidateSet:
    """Match candidates generated for one record from the rule table."""

    canonical_name: str | None
    certificate_id: str | None
    birthdays: tuple[str, ...]
    raw_name: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "canonical_name": self.canonical_name,
            "certificate_id": self.certificate_id,
            "birthdays": list(self.birthdays),
            "raw_name": self.raw_name,
        }


def build_candidates(record: Record, rules: Rules | Mapping[str, object] | None = None) -> CandidateSet:
    """Expose the candidates the engine would derive for one record.

    Useful for auditors: it shows how transliteration, character aliases and the
    day/month-swap marker turn raw values into comparable tokens.
    """
    parsed = rules if isinstance(rules, Rules) else load_rules(rules)
    raw_name = record.fields.get(NAME)
    raw_cert = record.fields.get(CERTIFICATE_ID)
    raw_birth = record.fields.get(BIRTHDAY)
    return CandidateSet(
        canonical_name=normalise_name(raw_name, parsed) if raw_name else None,
        certificate_id=normalise_certificate(raw_cert) if raw_cert else None,
        birthdays=(
            birthday_candidates(raw_birth, parsed, record.markers) if raw_birth else ()
        ),
        raw_name=raw_name,
    )


@dataclass
class _Effective:
    """A record after manual corrections, with all match tokens precomputed."""

    record: Record
    fields: dict[str, str]
    correction_ids: dict[str, str]
    name_token: str | None
    cert_token: str | None
    birth_tokens: frozenset[str]
    birth_base: str | None

    def has(self, field_name: str) -> bool:
        return field_name in self.fields

    def native(self, field_name: str) -> bool:
        return field_name in self.record.fields

    @property
    def source(self) -> Source:
        return self.record.source

    @property
    def record_id(self) -> str:
        return self.record.record_id


def _apply_corrections(
    records: Sequence[Record],
    corrections: Sequence[ManualCorrection],
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str]]:
    """Return effective raw fields and correction ids per record, plus notes."""
    by_id = {r.record_id: i for i, r in enumerate(records)}
    effective: list[dict[str, str]] = [dict(r.fields) for r in records]
    corr_ids: list[dict[str, str]] = [{} for _ in records]
    notes: list[str] = []

    for corr in corrections:
        idx = by_id.get(corr.target_record_id)
        if idx is None:
            notes.append(
                f"correction {corr.correction_id!r} targets unknown record "
                f"{corr.target_record_id!r}; ignored"
            )
            continue
        designated = corr.designated_field
        if designated not in corr.fields:
            notes.append(
                f"correction {corr.correction_id!r} does not supply its designated "
                f"field {designated!r}; ignored"
            )
            continue
        extras = sorted(set(corr.fields) - {designated})
        if extras:
            notes.append(
                f"correction {corr.correction_id!r} supplied extra fields "
                f"{extras} but may only replace {designated!r}; extras ignored"
            )
        previous = effective[idx].get(designated)
        effective[idx][designated] = corr.fields[designated]
        corr_ids[idx][designated] = corr.correction_id
        notes.append(
            f"correction {corr.correction_id!r} replaced {designated!r} on record "
            f"{corr.target_record_id!r} (was {previous!r}, now "
            f"{corr.fields[designated]!r})"
        )
    return effective, corr_ids, notes


def _make_effective(
    records: Sequence[Record],
    effective: Sequence[Mapping[str, str]],
    corr_ids: Sequence[Mapping[str, str]],
    rules: Rules,
) -> list[_Effective]:
    out: list[_Effective] = []
    for record, fields, cids in zip(records, effective, corr_ids):
        raw_name = fields.get(NAME)
        raw_cert = fields.get(CERTIFICATE_ID)
        raw_birth = fields.get(BIRTHDAY)
        out.append(
            _Effective(
                record=record,
                fields=dict(fields),
                correction_ids=dict(cids),
                name_token=normalise_name(raw_name, rules) if raw_name else None,
                cert_token=normalise_certificate(raw_cert) if raw_cert else None,
                birth_tokens=frozenset(
                    birthday_candidates(raw_birth, rules, record.markers)
                )
                if raw_birth
                else frozenset(),
                birth_base=normalise_birthday(raw_birth) if raw_birth else None,
            )
        )
    return out


def _compatible(a: _Effective, b: _Effective) -> bool:
    """Two records may describe the same person without contradiction."""
    if a.cert_token and b.cert_token and a.cert_token != b.cert_token:
        return False
    if a.birth_tokens and b.birth_tokens and not (a.birth_tokens & b.birth_tokens):
        return False
    return True


def _group(
    effs: Sequence[_Effective],
) -> tuple[list[list[int]], dict[int, set[str]]]:
    """Cluster record indices into candidate subjects.

    Only strong evidence (a shared certificate number) or a name anchor merges
    records, and a merge is refused when it would create a contradiction.  Name
    alone is a *candidate* signal, never a licence to concatenate fields.
    """
    groups: list[list[int]] = []
    assigned: dict[int, int] = {}
    flags: dict[int, set[str]] = defaultdict(set)

    # 1. Cluster by exact certificate number (strong evidence).
    cert_to_idx: dict[str, list[int]] = defaultdict(list)
    for i, e in enumerate(effs):
        if e.cert_token:
            cert_to_idx[e.cert_token].append(i)
    for idxs in cert_to_idx.values():
        gid = len(groups)
        groups.append(sorted(idxs))
        for i in idxs:
            assigned[i] = gid

    # 2. Try to attach certificate-less records to a name-matching group.
    uncertified_by_name: dict[str, list[int]] = defaultdict(list)
    uncertified_noname: list[int] = []
    for i, e in enumerate(effs):
        if e.cert_token:
            continue
        if e.name_token is None:
            uncertified_noname.append(i)
        else:
            uncertified_by_name[e.name_token].append(i)

    for name, idxs in uncertified_by_name.items():
        for i in idxs:
            candidates = []
            for gid, group in enumerate(groups):
                if not any(effs[m].name_token == name for m in group):
                    continue
                if all(_compatible(effs[i], effs[m]) for m in group):
                    candidates.append(gid)
            if len(candidates) == 1:
                gid = candidates[0]
                groups[gid].append(i)
                groups[gid].sort()
                assigned[i] = gid
            elif len(candidates) > 1:
                # Same name fits several people; do not guess.
                flags[i].add("ambiguous_name_attach")

    # 3. Remaining certificate-less, same-name records form their own candidate
    #    groups, split whenever birthdays contradict.
    for name, idxs in sorted(uncertified_by_name.items()):
        remaining = [i for i in idxs if i not in assigned]
        clusters: list[list[int]] = []
        for i in sorted(remaining, key=lambda k: effs[k].record_id):
            for cluster in clusters:
                if all(_compatible(effs[i], effs[m]) for m in cluster):
                    cluster.append(i)
                    break
            else:
                clusters.append([i])
        for cluster in clusters:
            gid = len(groups)
            groups.append(cluster)
            for i in cluster:
                assigned[i] = gid

    # 4. Name-less, certificate-less records stand alone.
    for i in sorted(uncertified_noname, key=lambda k: effs[k].record_id):
        gid = len(groups)
        groups.append([i])
        assigned[i] = gid

    return groups, flags


def _anchor_key(e: _Effective) -> tuple[object, ...]:
    native_pair = e.native(CERTIFICATE_ID) and e.native(BIRTHDAY)
    has_cert = e.cert_token is not None
    has_birth = e.birth_base is not None
    issuer_pair = e.source is Source.ISSUER and native_pair and has_cert and has_birth
    pair = has_cert and has_birth
    return (
        -int(issuer_pair),
        -int(pair),
        -int(e.source is Source.ISSUER),
        -int(has_cert),
        -int(has_birth),
        -int(e.name_token is not None),
        e.record_id,
    )


def _build_subject(
    members: Sequence[_Effective],
    flagged_record_ids: frozenset[str],
    rules: Rules,
) -> Subject:
    name_tokens = {e.name_token for e in members if e.name_token}
    cert_tokens = {e.cert_token for e in members if e.cert_token}
    birthday_sets = [e.birth_tokens for e in members if e.birth_tokens]
    birthday_intersection = (
        frozenset.intersection(*birthday_sets) if birthday_sets else frozenset()
    )

    conflicts: dict[str, tuple[str, ...]] = {}
    reasons: list[str] = []

    if len(name_tokens) > 1:
        conflicts["name"] = tuple(sorted(name_tokens))
        reasons.append(
            "records grouped together disagree on the name: "
            + ", ".join(sorted(name_tokens))
        )
    if len(cert_tokens) > 1:
        conflicts["certificate_id"] = tuple(sorted(cert_tokens))
        reasons.append(
            "conflicting certificate numbers: " + ", ".join(sorted(cert_tokens))
        )
    if len(birthday_sets) > 1 and not birthday_intersection:
        unions = sorted({b for s in birthday_sets for b in s})
        conflicts["birthday"] = tuple(unions)
        reasons.append("records disagree on the birthday: " + ", ".join(unions))

    anchor = sorted(members, key=_anchor_key)[0]

    resolved: dict[str, str] = {}
    provenance: dict[str, Provenance] = {}

    def _provenance(e: _Effective, field_name: str, fallback: str) -> Provenance:
        return Provenance(
            record_id=e.record_id,
            source=e.source,
            raw_value=e.fields.get(field_name, fallback),
            correction_id=e.correction_ids.get(field_name),
        )

    # Name: prefer the anchor, otherwise a single consistent spelling.
    if anchor.name_token:
        resolved[NAME] = anchor.name_token
        provenance[NAME] = _provenance(anchor, NAME, anchor.name_token)
    elif len(name_tokens) == 1:
        token = next(iter(name_tokens))
        source_rec = next(e for e in members if e.name_token == token)
        resolved[NAME] = token
        provenance[NAME] = _provenance(source_rec, NAME, token)

    # Determine day/month ambiguity on the anchor.
    anchor_ambiguous = sorted(anchor.birth_tokens) if len(anchor.birth_tokens) > 1 else []
    ambiguous_birthdays = tuple(anchor_ambiguous)

    # Certificate number and birthday come from the anchor only.  Never take one
    # from one record and the other from another.
    if anchor.cert_token:
        resolved[CERTIFICATE_ID] = anchor.cert_token
        provenance[CERTIFICATE_ID] = _provenance(
            anchor, CERTIFICATE_ID, anchor.cert_token
        )
    if anchor.birth_base and not anchor_ambiguous:
        resolved[BIRTHDAY] = anchor.birth_base
        provenance[BIRTHDAY] = _provenance(anchor, BIRTHDAY, anchor.birth_base)

    blocked: list[str] = []
    for field_name in (CERTIFICATE_ID, BIRTHDAY):
        if field_name in resolved:
            continue
        present = [e for e in members if e.has(field_name)]
        if present:
            if field_name == BIRTHDAY and anchor_ambiguous:
                reasons.append(
                    f"birthday on record {anchor.record_id!r} is day/month "
                    "ambiguous (" + ", ".join(ambiguous_birthdays) + "); no single "
                    "value is resolved"
                )
            else:
                blocked.append(field_name)
                reasons.append(
                    f"{field_name!r} is present in record(s) "
                    + ", ".join(sorted(e.record_id for e in present))
                    + " but not in the same record as the other identity field; "
                    "withheld so same-name candidates are not stitched into a "
                    "complete-looking document"
                )

    # Issuer attestation: a single issuer record must natively carry both the
    # certificate number and the birthday.
    issuer_pair_record = None
    for e in members:
        if (
            e.source is Source.ISSUER
            and e.native(CERTIFICATE_ID)
            and e.native(BIRTHDAY)
            and e.cert_token is not None
            and e.birth_base is not None
        ):
            issuer_pair_record = e
            break

    # If a manual correction introduced a pair field onto the issuer record that
    # was not natively there, that field is human evidence, not issuer evidence.
    for e in members:
        if e.source is not Source.ISSUER:
            continue
        for field_name in (CERTIFICATE_ID, BIRTHDAY):
            if field_name in e.correction_ids and not e.native(field_name):
                reasons.append(
                    f"record {e.record_id!r} is issuer-attested but its "
                    f"{field_name!r} was supplied by manual correction "
                    f"{e.correction_ids[field_name]!r}; a human-supplied field "
                    "cannot stand in for issuer attestation"
                )

    # Day/month ambiguity notes for every member.
    for e in sorted(members, key=lambda x: x.record_id):
        if rules.day_month_swap_marker in e.record.markers and len(e.birth_tokens) > 1:
            reasons.append(
                f"record {e.record_id!r} carries the day/month-swap marker; "
                "birthday readings are " + ", ".join(sorted(e.birth_tokens))
            )

    # Manual corrections are called out explicitly.
    for e in sorted(members, key=lambda x: x.record_id):
        for field_name in sorted(e.correction_ids):
            reasons.append(
                f"manual correction {e.correction_ids[field_name]!r} supplied "
                f"{field_name!r} for record {e.record_id!r}"
            )

    # Ambiguity flags raised during grouping.
    for e in sorted(members, key=lambda x: x.record_id):
        if e.record_id in flagged_record_ids:
            reasons.append(
                f"record {e.record_id!r} matches the name of more than one "
                "identity; kept as a separate candidate"
            )

    missing: list[str] = []
    if NAME not in resolved:
        missing.append("name")
    if CERTIFICATE_ID not in resolved:
        missing.append("certificate_id")
    if BIRTHDAY not in resolved:
        missing.append("birthday")
    if issuer_pair_record is None:
        missing.append("issuer_attested_pair")
        reasons.append(
            "no single issuer record natively attests the certificate number and "
            "the birthday as a pair"
        )
    if ambiguous_birthdays:
        missing.append("unambiguous_birthday")
    if conflicts:
        missing.append("conflict_resolution")
    missing_evidence = tuple(sorted(set(missing)))

    document_complete = any(
        e.cert_token is not None and e.birth_base is not None for e in members
    )

    observations = []
    for e in sorted(members, key=lambda x: x.record_id):
        for field_name in sorted(e.fields):
            raw = e.fields[field_name]
            if field_name == NAME:
                token = e.name_token
            elif field_name == CERTIFICATE_ID:
                token = e.cert_token
            elif field_name == BIRTHDAY:
                token = e.birth_base
            else:
                token = None
            observations.append(
                Observation(
                    record_id=e.record_id,
                    source=e.source,
                    field=field_name,
                    raw_value=raw,
                    resolved_value=token,
                    correction_id=e.correction_ids.get(field_name),
                )
            )

    spelling_variants = tuple(
        sorted(
            {
                e.record.fields.get(NAME)
                for e in members
                if e.record.fields.get(NAME)
            }
        )
    )

    record_ids = tuple(sorted(e.record_id for e in members))
    sources = tuple(sorted({e.source for e in members}, key=lambda s: s.value))
    identity_key = (
        f"{(resolved.get(NAME) or 'noname')}"
        f"|{resolved.get(CERTIFICATE_ID) or '-'}"
        f"|{record_ids[0]}"
    )

    return Subject(
        identity_key=identity_key,
        status=Status.PENDING if missing_evidence else Status.CONFIRMED,
        name=resolved.get(NAME),
        resolved_fields=resolved,
        provenance=provenance,
        record_ids=record_ids,
        sources=sources,
        spelling_variants=spelling_variants,
        missing_evidence=missing_evidence,
        review_reasons=tuple(dict.fromkeys(reasons)),
        blocked_fields=tuple(blocked),
        conflicts=conflicts,
        document_complete=document_complete,
        ambiguous_birthdays=ambiguous_birthdays,
        observations=tuple(observations),
    )


def review(
    records: Iterable[Record],
    rules: Mapping[str, object] | Rules | None = None,
    corrections: Iterable[ManualCorrection] | None = None,
) -> ReviewResult:
    """Review the records at the desk and return confirmed / pending subjects."""
    parsed_rules = rules if isinstance(rules, Rules) else load_rules(rules)

    records = list(records)
    corrections = list(corrections or ())

    effective_fields, corr_ids, correction_notes = _apply_corrections(
        records, corrections
    )
    effs = _make_effective(records, effective_fields, corr_ids, parsed_rules)
    groups, flags = _group(effs)

    subjects: list[Subject] = []
    for members in groups:
        member_effs = [effs[i] for i in members]
        flagged_ids = frozenset(effs[i].record_id for i in members if flags.get(i))
        subjects.append(_build_subject(member_effs, flagged_ids, parsed_rules))

    # Ensure identity keys are unique even in pathological inputs.
    seen: dict[str, int] = defaultdict(int)
    for subject in subjects:
        base = subject.identity_key
        seen[base] += 1
        if seen[base] > 1:
            subject.identity_key = f"{base}#{seen[base]}"

    notes: list[str] = list(correction_notes)

    # Report same-name candidate families without merging them.
    by_name: dict[str, list[Subject]] = defaultdict(list)
    for subject in subjects:
        if subject.name:
            by_name[subject.name].append(subject)
    for name, family in sorted(by_name.items()):
        if len(family) > 1:
            ids = sorted(rid for s in family for rid in s.record_ids)
            notes.append(
                f"same name {name!r} is claimed by {len(family)} separate "
                f"candidate subjects over records {ids}; they are reported "
                "separately and their fields are not combined"
            )
            for subject in family:
                subject.review_reasons = subject.review_reasons + (
                    "same-name candidates were kept separate; evidence must be "
                    "resolved per record before any field is combined",
                )

    confirmed = tuple(
        sorted(
            (s for s in subjects if s.status is Status.CONFIRMED),
            key=lambda s: s.identity_key,
        )
    )
    pending = tuple(
        sorted(
            (s for s in subjects if s.status is Status.PENDING),
            key=lambda s: s.identity_key,
        )
    )
    return ReviewResult(confirmed=confirmed, pending=pending, notes=tuple(notes))
