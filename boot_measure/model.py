"""Data model for boot-measurement verification.

The model mirrors the acceptance-review vocabulary of the task:

* :class:`LibrarySpec` -- a 摘要库 (digest bank), bound to one hash algorithm;
* :class:`Event` -- an ordered 按序事件 (normal extend / marker / signed reset);
* :class:`Checkpoint` -- a 检查点 carrying sign-off status and expected register
  values;
* :class:`VerificationReport` and the result records -- the three-way verdict
  (匹配 / 明确不符 / 证据不足) plus per-coordinate evidence gaps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .encoding import (
    BootVerificationError,
    check_algorithm,
    normalize_coord_mapping,
    parse_hex,
    parse_signoff,
)

__all__ = [
    "Verdict",
    "EventKind",
    "EffectStatus",
    "LibrarySpec",
    "Event",
    "Checkpoint",
    "BootInput",
    "GapFinding",
    "EffectRecord",
    "EventRecord",
    "CoordinateResult",
    "CheckpointResult",
    "VerificationReport",
    "normalize_kind",
    "normalize_libraries",
]


# ---------------------------------------------------------------------------
# Constants / vocabularies
# ---------------------------------------------------------------------------


class Verdict:
    """Three-way checkpoint verdict."""

    MATCH = "match"                       # 匹配：重放值与检查点一致且链条完整
    MISMATCH = "mismatch"                 # 明确不符：链条可完整重放但值不一致
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # 证据不足：关键材料缺失

    LABELS_ZH = {
        MATCH: "匹配",
        MISMATCH: "明确不符",
        INSUFFICIENT_EVIDENCE: "证据不足",
    }

    ORDER = (MATCH, MISMATCH, INSUFFICIENT_EVIDENCE)


class EventKind:
    NORMAL = "normal"   # 普通事件：按库扩展寄存器
    MARKER = "marker"   # 标记类：只留在记录中
    RESET = "reset"     # 局部重置：仅在有签认时生效


_KIND_ALIASES: dict[str, str] = {
    "normal": EventKind.NORMAL,
    "event": EventKind.NORMAL,
    "measurement": EventKind.NORMAL,
    "extend": EventKind.NORMAL,
    "普通": EventKind.NORMAL,
    "普通事件": EventKind.NORMAL,
    "normal_event": EventKind.NORMAL,
    "marker": EventKind.MARKER,
    "mark": EventKind.MARKER,
    "annotation": EventKind.MARKER,
    "note": EventKind.MARKER,
    "marker_event": EventKind.MARKER,
    "标记": EventKind.MARKER,
    "标记类": EventKind.MARKER,
    "marker类": EventKind.MARKER,
    "reset": EventKind.RESET,
    "reset_event": EventKind.RESET,
    "partial_reset": EventKind.RESET,
    "local_reset": EventKind.RESET,
    "partial": EventKind.RESET,
    "局部重置": EventKind.RESET,
    "重置": EventKind.RESET,
}


def normalize_kind(raw: Any) -> str:
    if raw is None:
        return EventKind.NORMAL
    if not isinstance(raw, str):
        raise BootVerificationError(f"event kind must be a string, got {type(raw).__name__}")
    key = raw.strip().lower()
    if key in _KIND_ALIASES:
        return _KIND_ALIASES[key]
    # Chinese aliases are not lower-cased meaningfully; try the original too.
    if raw.strip() in _KIND_ALIASES:
        return _KIND_ALIASES[raw.strip()]
    raise BootVerificationError(
        f"unknown event kind {raw!r}; expected one of "
        f"normal/ marker/ reset (aliases accepted)"
    )


class EffectStatus:
    EXTENDED = "extended"                       # 普通事件成功扩展
    MARKER_ONLY = "marker_only"                 # 标记事件，仅记录
    RESET_APPLIED = "reset_applied"             # 有签认重置已应用
    RESET_IGNORED_UNSIGNED = "reset_ignored_unsigned"  # 无签认重置被忽略
    MISSING_MATERIAL = "missing_material"       # 当前步缺少摘要材料
    BLOCKED_BY_GAP = "blocked_by_gap"           # 受此前缺证段阻塞，无法重放


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LibrarySpec:
    """A 摘要库: named digest bank backed by one hash algorithm."""

    name: str
    algorithm: str

    def __post_init__(self) -> None:
        check_algorithm(self.algorithm, what=f"digest library {self.name!r}")

    def digest(self, data: bytes) -> bytes:
        import hashlib

        return hashlib.new(self.algorithm, data).digest()


def normalize_libraries(data: Any) -> dict[str, LibrarySpec]:
    """Normalize library declarations.

    Accepted forms::

        {"sha256": "sha256"}
        {"sha256-bank": {"algorithm": "sha256"}}
        [{"name": "sha1-bank", "algorithm": "sha1"}, "sm3"]
    """
    libraries: dict[str, LibrarySpec] = {}
    if data is None:
        return libraries
    if isinstance(data, dict):
        for raw_name, spec in data.items():
            name = str(raw_name)
            if isinstance(spec, LibrarySpec):
                libraries[spec.name] = spec
                continue
            if isinstance(spec, str):
                algorithm = spec
                lib_name = name
            elif isinstance(spec, dict):
                algorithm = spec.get("algorithm") or spec.get("alg") or spec.get("hash")
                lib_name = str(spec.get("name", name))
            else:
                raise BootVerificationError(
                    f"libraries[{name!r}]: expected algorithm string or spec dict, "
                    f"got {type(spec).__name__}"
                )
            if not algorithm:
                raise BootVerificationError(
                    f"libraries[{name!r}]: missing 'algorithm' (e.g. \"sha256\")"
                )
            libraries[lib_name] = LibrarySpec(name=lib_name, algorithm=str(algorithm))
        return libraries
    if isinstance(data, (list, tuple)):
        for item in data:
            if isinstance(item, LibrarySpec):
                libraries[item.name] = item
            elif isinstance(item, str):
                libraries[item] = LibrarySpec(name=item, algorithm=item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("id")
                algorithm = item.get("algorithm") or item.get("alg") or item.get("hash")
                if not name or not algorithm:
                    raise BootVerificationError(
                        f"library entry {item!r} needs 'name' and 'algorithm'"
                    )
                libraries[str(name)] = LibrarySpec(str(name), str(algorithm))
            else:
                raise BootVerificationError(
                    f"library entry {item!r}: unsupported type {type(item).__name__}"
                )
        return libraries
    raise BootVerificationError(
        f"libraries: expected mapping or list, got {type(data).__name__}"
    )


@dataclass
class Event:
    """One ordered event in a cold-boot measurement log.

    Attributes
    ----------
    id:
        Optional stable event identifier (used by checkpoint ``at_event`` and
        by gap findings).
    kind:
        One of :class:`EventKind`.
    register / registers:
        Target register id(s).  A normal event extends the Cartesian
        product of ``libraries`` x ``registers`` (normally one register).
    libraries:
        Names of the digest libraries this event lists.
    payload:
        Raw payload bytes retained by the event.  When present, the event
        digest for every library is ``H_lib_algorithm(payload)``.
    payload_text:
        Optional UTF-8 text payload (converted to bytes).
    digests:
        Retained event digests keyed by hash algorithm name (or library
        name).  Used when the raw payload is not available.
    signed:
        Sign-off status of a reset event.  Only signed resets take effect.
    reset_values:
        Explicit new initial values for reset targets, keyed by
        ``(library, register)``.
    new_initial:
        Shorthand reset value applied to every ``libraries`` x ``registers``
        target when ``reset_values`` is empty.
    note:
        Free-form annotation (kept in the record).
    """

    id: str | None = None
    kind: str = EventKind.NORMAL
    register: str | None = None
    registers: list[str] = field(default_factory=list)
    libraries: list[str] = field(default_factory=list)
    payload: bytes | None = None
    payload_text: str | None = None
    digests: dict[str, bytes] = field(default_factory=dict)
    signed: bool = False
    reset_values: dict[tuple[str, str], bytes] = field(default_factory=dict)
    new_initial: bytes | None = None
    note: str | None = None

    def target_registers(self) -> list[str]:
        regs: list[str] = []
        if self.register is not None:
            regs.append(str(self.register))
        for reg in self.registers:
            reg = str(reg)
            if reg not in regs:
                regs.append(reg)
        return regs

    def effective_payload(self) -> bytes | None:
        if self.payload is not None:
            return bytes(self.payload)
        if self.payload_text is not None:
            return self.payload_text.encode("utf-8")
        return None

    @classmethod
    def from_dict(cls, data: Any, index: int = 0) -> "Event":
        if isinstance(data, Event):
            return data
        if not isinstance(data, dict):
            raise BootVerificationError(
                f"events[{index}]: expected mapping, got {type(data).__name__}"
            )
        where = f"events[{index}]"
        kind = normalize_kind(data.get("kind", data.get("type", EventKind.NORMAL)))

        raw_id = data.get("id", data.get("event_id", data.get("seq_id")))
        event_id = str(raw_id) if raw_id is not None else None

        payload = None
        if data.get("payload") is not None:
            payload = parse_hex(data["payload"], field=f"{where}.payload")
        payload_text = data.get("payload_text", data.get("raw_text"))
        if payload_text is not None and not isinstance(payload_text, str):
            raise BootVerificationError(f"{where}.payload_text must be a string")

        digests: dict[str, bytes] = {}
        raw_digests = data.get("digests", data.get("summaries"))
        if raw_digests is None and data.get("digest") is not None:
            alg = data.get("digest_algorithm") or data.get("algorithm") or data.get("alg")
            if not alg:
                raise BootVerificationError(
                    f"{where}: single 'digest' requires 'digest_algorithm'"
                )
            raw_digests = {str(alg): data["digest"]}
        if raw_digests is not None:
            if not isinstance(raw_digests, dict):
                raise BootVerificationError(
                    f"{where}.digests must be a mapping of algorithm -> hex digest"
                )
            for alg, value in raw_digests.items():
                digests[str(alg)] = parse_hex(
                    value, field=f"{where}.digests[{alg}]"
                )

        signed = parse_signoff(
            data.get("signed", data.get("acknowledged", data.get("signoff"))),
            default=False,
        )

        reset_values = normalize_coord_mapping(
            data.get("values", data.get("reset_values")), field=f"{where}.values"
        )

        new_initial = None
        if data.get("new_initial") is not None:
            new_initial = parse_hex(data["new_initial"], field=f"{where}.new_initial")
        elif data.get("initial") is not None and kind == EventKind.RESET:
            new_initial = parse_hex(data["initial"], field=f"{where}.initial")

        register = data.get("register", data.get("pcr", data.get("register_id")))
        raw_registers = data.get("registers", data.get("pcrs")) or []
        if isinstance(raw_registers, str):
            raw_registers = [raw_registers]
        registers = [str(r) for r in raw_registers]

        raw_libraries = data.get("libraries", data.get("banks", data.get("library"))) or []
        if isinstance(raw_libraries, str):
            raw_libraries = [raw_libraries]
        libraries = [str(x) for x in raw_libraries]

        note = data.get("note", data.get("label", data.get("message", data.get("description"))))
        if note is not None and not isinstance(note, str):
            note = str(note)

        return cls(
            id=event_id,
            kind=kind,
            register=str(register) if register is not None else None,
            registers=registers,
            libraries=libraries,
            payload=payload,
            payload_text=payload_text,
            digests=digests,
            signed=signed,
            reset_values=reset_values,
            new_initial=new_initial,
            note=note,
        )


@dataclass
class Checkpoint:
    """A checkpoint at a position in the ordered event stream.

    ``after`` is the number of events already applied (0 = before the first
    event; ``len(events)`` = after the last).  ``at_event`` may name an event
    id and places the checkpoint immediately after that event.  When neither
    is given the checkpoint is placed at the end of the stream.
    """

    id: str
    after: int | None = None
    at_event: str | None = None
    signed: bool = False
    values: dict[tuple[str, str], bytes] = field(default_factory=dict)
    note: str | None = None

    @classmethod
    def from_dict(cls, data: Any, index: int = 0) -> "Checkpoint":
        if isinstance(data, Checkpoint):
            return data
        if not isinstance(data, dict):
            raise BootVerificationError(
                f"checkpoints[{index}]: expected mapping, got {type(data).__name__}"
            )
        where = f"checkpoints[{index}]"
        raw_id = data.get("id", data.get("name", data.get("checkpoint_id")))
        if raw_id is None:
            raise BootVerificationError(f"{where}: checkpoint requires an 'id'")
        cp_id = str(raw_id)

        after: int | None = None
        raw_after = data.get("after", data.get("position", data.get("after_events")))
        if raw_after is not None:
            if isinstance(raw_after, bool):
                raise BootVerificationError(f"{where}.after must be an integer")
            if isinstance(raw_after, int):
                after = raw_after
            elif isinstance(raw_after, str) and raw_after.strip().lstrip("-").isdigit():
                after = int(raw_after.strip())
            else:
                raise BootVerificationError(f"{where}.after must be an integer")

        at_event = data.get("at_event", data.get("after_event"))
        raw_at = data.get("at", data.get("step"))
        if at_event is None and isinstance(raw_at, str):
            at_event = raw_at
        if after is None and isinstance(raw_at, int) and not isinstance(raw_at, bool):
            after = raw_at

        signed = parse_signoff(
            data.get("signed", data.get("acknowledged", data.get("signoff"))),
            default=False,
        )
        values = normalize_coord_mapping(
            data.get("values", data.get("registers", data.get("expected"))),
            field=f"{where}.values",
        )
        note = data.get("note", data.get("label"))
        if note is not None and not isinstance(note, str):
            note = str(note)

        return cls(
            id=cp_id,
            after=after,
            at_event=str(at_event) if at_event is not None else None,
            signed=signed,
            values=values,
            note=note,
        )


@dataclass
class BootInput:
    """Everything needed to verify one cold-boot measurement."""

    libraries: dict[str, LibrarySpec]
    initial: dict[tuple[str, str], bytes]
    events: list[Event]
    checkpoints: list[Checkpoint]
    boot_id: str | None = None
    coord_sep: str = ":"

    @classmethod
    def from_dict(cls, data: Any) -> "BootInput":
        if isinstance(data, BootInput):
            return data
        if not isinstance(data, dict):
            raise BootVerificationError(
                f"BootInput must be a mapping, got {type(data).__name__}"
            )
        boot_id = data.get("boot_id") or data.get("id") or data.get("boot")
        libraries = normalize_libraries(
            data.get("libraries", data.get("digest_libraries", data.get("banks")))
        )
        initial = normalize_coord_mapping(
            data.get("initial", data.get("initial_values", data.get("registers_initial"))),
            field="initial",
            sep=str(data.get("coord_sep", ":")),
        )
        events_raw = data.get("events", data.get("event_log", []))
        if not isinstance(events_raw, (list, tuple)):
            raise BootVerificationError("'events' must be a list")
        events = [Event.from_dict(e, i) for i, e in enumerate(events_raw)]

        cps_raw = data.get("checkpoints", data.get("checkpoint_log", []))
        if not isinstance(cps_raw, (list, tuple)):
            raise BootVerificationError("'checkpoints' must be a list")
        checkpoints = [Checkpoint.from_dict(c, i) for i, c in enumerate(cps_raw)]

        sep = str(data.get("coord_sep", ":"))
        return cls(
            libraries=libraries,
            initial=initial,
            events=events,
            checkpoints=checkpoints,
            boot_id=str(boot_id) if boot_id is not None else None,
            coord_sep=sep,
        )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass
class GapFinding:
    """One continuous segment of a coordinate that cannot be verified.

    ``start_step`` is the 1-based ordinal of the first event that could not
    be replayed for ``(library, register)``; ``0`` means the cold-boot
    initial value itself is missing.  While the segment is open
    ``end_step``/``recovered_at_step`` are ``None``; a later signed reset
    that reinitializes the coordinate closes the segment.
    """

    library: str
    register: str
    start_step: int
    reason: str
    event_id: str | None = None
    detail: str | None = None
    end_step: int | None = None
    recovered_at_step: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "library": self.library,
            "register": self.register,
            "coordinate": f"{self.library}:{self.register}",
            "start_step": self.start_step,
            "event_id": self.event_id,
            "reason": self.reason,
            "detail": self.detail,
            "end_step": self.end_step,
            "recovered_at_step": self.recovered_at_step,
        }


@dataclass
class EffectRecord:
    """What the engine did with one event x one coordinate."""

    step: int
    event_id: str | None
    library: str | None
    register: str | None
    status: str
    algorithm: str | None = None
    event_digest: str | None = None
    before: str | None = None
    after: str | None = None
    reason: str | None = None
    detail: str | None = None

    @property
    def coordinate(self) -> str | None:
        if self.library is not None and self.register is not None:
            return f"{self.library}:{self.register}"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "event_id": self.event_id,
            "library": self.library,
            "register": self.register,
            "coordinate": self.coordinate,
            "status": self.status,
            "algorithm": self.algorithm,
            "event_digest": self.event_digest,
            "before": self.before,
            "after": self.after,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass
class EventRecord:
    """The persistent record of one ordered event (markers included)."""

    step: int
    event_id: str | None
    kind: str
    note: str | None
    effects: list[EffectRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "event_id": self.event_id,
            "kind": self.kind,
            "note": self.note,
            "effects": [e.to_dict() for e in self.effects],
        }


@dataclass
class CoordinateResult:
    """Verdict detail for one checkpoint claim on one coordinate."""

    library: str
    register: str
    status: str
    expected: str | None = None
    computed: str | None = None
    gap_start_step: int | None = None
    reasons: list[str] = field(default_factory=list)
    detail: str | None = None

    @property
    def coordinate(self) -> str:
        return f"{self.library}:{self.register}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "library": self.library,
            "register": self.register,
            "coordinate": self.coordinate,
            "status": self.status,
            "status_zh": Verdict.LABELS_ZH.get(self.status, self.status),
            "expected": self.expected,
            "computed": self.computed,
            "gap_start_step": self.gap_start_step,
            "reasons": list(self.reasons),
            "detail": self.detail,
        }


@dataclass
class CheckpointResult:
    """Three-way verdict for one checkpoint."""

    id: str
    after: int
    signed: bool
    verdict: str
    claims: list[CoordinateResult] = field(default_factory=list)
    gaps: list[GapFinding] = field(default_factory=list)
    note: str | None = None

    @property
    def verdict_zh(self) -> str:
        return Verdict.LABELS_ZH.get(self.verdict, self.verdict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "after": self.after,
            "signed": self.signed,
            "verdict": self.verdict,
            "verdict_zh": self.verdict_zh,
            "note": self.note,
            "claims": [c.to_dict() for c in self.claims],
            "gaps": [g.to_dict() for g in self.gaps],
        }


@dataclass
class VerificationReport:
    """Full result of replaying one cold-boot measurement."""

    boot_id: str | None
    event_count: int
    checkpoint_count: int
    checkpoint_results: list[CheckpointResult]
    gaps: list[GapFinding]
    event_records: list[EventRecord]
    coordinate_states: list[dict[str, Any]]
    summary: dict[str, Any]

    def verdict_map(self) -> dict[str, str]:
        """Map checkpoint id -> verdict code."""
        return {cp.id: cp.verdict for cp in self.checkpoint_results}

    def verdicts_zh(self) -> dict[str, str]:
        return {cp.id: cp.verdict_zh for cp in self.checkpoint_results}

    def gaps_for(self, library: str, register: str) -> list[GapFinding]:
        return [g for g in self.gaps if g.library == library and g.register == register]

    def to_dict(self) -> dict[str, Any]:
        return {
            "boot_id": self.boot_id,
            "event_count": self.event_count,
            "checkpoint_count": self.checkpoint_count,
            "summary": self.summary,
            "checkpoints": [c.to_dict() for c in self.checkpoint_results],
            "gaps": [g.to_dict() for g in self.gaps],
            "event_records": [e.to_dict() for e in self.event_records],
            "coordinate_states": self.coordinate_states,
        }

    def to_json(self, indent: int | None = 2, ensure_ascii: bool = False) -> str:
        import json

        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=ensure_ascii)
