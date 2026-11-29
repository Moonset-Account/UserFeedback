"""Loading synthetic event streams from plain JSON-like records.

The compliance engine itself is deliberately independent of any file format.
This module is the thin, strict adapter used by the CLI and by tests: it turns
dictionaries into :class:`~throttle_compliance.model.Event` /
:class:`~throttle_compliance.model.ThrottleRule` values and rejects malformed
input with a precise error instead of guessing.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Sequence

from .model import (
    ComplianceConfig,
    Event,
    EventKind,
    Party,
    ThrottleRule,
)

_KINDS = {
    "request": EventKind.REQUEST,
    "ack": EventKind.ACK,
}
_PARTIES = {"caller": Party.CALLER, "callee": Party.CALLEE}


def _require(record: Mapping[str, Any], field: str, where: str) -> Any:
    if field not in record:
        raise ValueError(f"{where}: missing required field {field!r}")
    return record[field]


def _int_field(record: Mapping[str, Any], field: str, where: str, default=None):
    if field not in record:
        if default is None:
            raise ValueError(f"{where}: missing required field {field!r}")
        return default
    value = record[field]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{where}: field {field!r} must be an int, got {value!r}")
    return value


def event_from_record(record: Mapping[str, Any], where: str = "event") -> Event:
    """Build one :class:`Event` from a mapping."""
    event_id = str(_require(record, "event_id", where))
    kind_raw = _require(record, "kind", where)
    if not isinstance(kind_raw, str) or kind_raw.lower() not in _KINDS:
        raise ValueError(
            f"{where}: unknown kind {kind_raw!r}; expected one of {sorted(_KINDS)}"
        )
    party_raw = _require(record, "party", where)
    if not isinstance(party_raw, str) or party_raw.lower() not in _PARTIES:
        raise ValueError(f"{where}: unknown party {party_raw!r}")
    correlation_id = str(_require(record, "correlation_id", where))
    return Event(
        event_id=event_id,
        kind=_KINDS[kind_raw.lower()],
        party=_PARTIES[party_raw.lower()],
        ts_ns=_int_field(record, "ts_ns", where),
        correlation_id=correlation_id,
        seq=_int_field(record, "seq", where, default=0),
    )


def events_from_records(
    records: Iterable[Mapping[str, Any]], *, strict: bool = True
) -> List[Event]:
    """Build a list of events; with ``strict`` also reject duplicate ids."""
    events: List[Event] = []
    seen = set()
    for index, record in enumerate(records):
        where = f"event[{index}]"
        if not isinstance(record, Mapping):
            raise TypeError(f"{where}: expected a mapping, got {type(record).__name__}")
        event = event_from_record(record, where)
        if strict and event.event_id in seen:
            raise ValueError(f"{where}: duplicate event_id {event.event_id!r}")
        seen.add(event.event_id)
        events.append(event)
    return events


def rule_from_record(record: Mapping[str, Any], where: str = "rule") -> ThrottleRule:
    """Build one :class:`ThrottleRule` from a mapping."""
    return ThrottleRule(
        rule_id=str(_require(record, "rule_id", where)),
        window_ns=_int_field(record, "window_ns", where),
        max_acks=_int_field(record, "max_acks", where),
        effective_from_ns=_int_field(record, "effective_from_ns", where),
        effective_to_ns=(
            None
            if record.get("effective_to_ns") is None
            else _int_field(record, "effective_to_ns", where)
        ),
    )


def config_from_dict(spec: Mapping[str, Any]) -> ComplianceConfig:
    """Build a :class:`ComplianceConfig` from a mapping.

    Expected shape::

        {
          "late_cap_ns": 5000000000,
          "rules_by_party": {
            "caller": [{"rule_id": ..., "window_ns": ..., "max_acks": ...,
                        "effective_from_ns": ..., "effective_to_ns": ...}],
            "callee": [...]
          }
        }
    """
    if not isinstance(spec, Mapping):
        raise TypeError("config must be a mapping")
    rules_by_party: Dict[Party, List[ThrottleRule]] = {}
    raw_rules = spec.get("rules_by_party") or {}
    if not isinstance(raw_rules, Mapping):
        raise TypeError("rules_by_party must be a mapping")
    for party_raw, rules in raw_rules.items():
        if not isinstance(party_raw, str) or party_raw.lower() not in _PARTIES:
            raise ValueError(f"unknown party {party_raw!r} in rules_by_party")
        if not isinstance(rules, Sequence) or isinstance(rules, (str, bytes)):
            raise TypeError(f"rules for {party_raw!r} must be a sequence")
        rules_by_party[_PARTIES[party_raw.lower()]] = [
            rule_from_record(rule, f"rule[{party_raw}][{i}]")
            for i, rule in enumerate(rules)
        ]
    return ComplianceConfig(
        rules_by_party=rules_by_party,
        late_cap_ns=_int_field(spec, "late_cap_ns", "config", default=0),
    )
