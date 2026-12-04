"""Program data model and strict loader for restricted-plugin instruction maps.

The loader accepts a closed schema only: instruction records may contain a
fixed set of keys, handles/slots are plain non-negative integers, and no field
exists that could carry a buffer address.  Unknown keys are rejected at every
level, so an address cannot be smuggled in.

Accepted JSON document::

    {
      "version": 1,                 # optional, must be 1 if present
      "entry": 0,                   # instruction id where loading begins
      "slot_count": 3,              # fixed number of slots, >= 1
      "instructions": [
        {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
        {"id": 1, "op": "borrow",  "handle": 7, "slot": 1, "next": [2]},
        {"id": 2, "op": "end_borrow", "handle": 7, "slot": 1, "next": [3]},
        {"id": 3, "op": "destroy", "handle": 7, "next": [4]},
        {"id": 4, "op": "exit"}
      ]
    }
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

STATE_OPS = ("acquire", "move", "borrow", "end_borrow", "destroy")
CONTROL_OPS = ("jump", "throw", "branch")
EXIT_OP = "exit"
ALL_OPS = STATE_OPS + CONTROL_OPS + (EXIT_OP,)

# Exact number of successors each non-exit op must declare.
SUCCESSOR_COUNT = {
    "acquire": 1,
    "move": 1,
    "borrow": 1,
    "end_borrow": 1,
    "destroy": 1,
    "jump": 1,
    "throw": 1,   # exception edge into an independent clean-up entry
    "branch": 2,
}

# Per-op payload fields (besides id/op/next).
_OP_FIELDS = {
    "acquire": ("handle", "slot"),
    "move": ("handle", "to"),
    "borrow": ("handle", "slot"),
    "end_borrow": ("handle", "slot"),
    "destroy": ("handle",),
    "jump": (),
    "throw": (),
    "branch": (),
    "exit": (),
}
# Documentary only: branch conditions are always treated as either outcome.
_EXTRA_KEYS = {"branch": frozenset({"guard"})}
# `next` is allowed on every non-exit op, including branch.
_ALLOW_NEXT_OPS = frozenset(STATE_OPS + CONTROL_OPS)

TOP_LEVEL_KEYS = frozenset({"version", "entry", "slot_count", "instructions"})
TOP_LEVEL_REQUIRED = frozenset({"entry", "slot_count", "instructions"})


class ProgramFormatError(ValueError):
    """The instruction map does not conform to the closed schema."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(value: Any, where: str) -> int:
    if not _is_int(value):
        raise ProgramFormatError(f"{where} must be an integer, got {value!r}")
    return int(value)


def _require_list(value: Any, where: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ProgramFormatError(f"{where} must be a list of instruction ids")
    return value


@dataclass(frozen=True)
class Instruction:
    """One validated instruction; unused payload fields stay ``None``."""

    id: int
    op: str
    handle: int | None = None
    slot: int | None = None
    to: int | None = None
    next: tuple[int, ...] = ()
    guard: bool | None = None


@dataclass(frozen=True)
class Program:
    entry: int
    slot_count: int
    instructions: tuple[Instruction, ...]
    by_id: Mapping[int, Instruction] = field(repr=False, compare=False)

    @property
    def exit_ids(self) -> tuple[int, ...]:
        return tuple(i.id for i in self.instructions if i.op == EXIT_OP)


def parse_program(source: Any) -> Program:
    """Validate an already JSON-decoded document and return a ``Program``.

    Raises ``ProgramFormatError`` with a location on any schema violation.
    """

    if not isinstance(source, Mapping):
        raise ProgramFormatError("program must be a JSON object")

    extra = set(source) - TOP_LEVEL_KEYS
    if extra:
        raise ProgramFormatError(
            f"program has unsupported keys: {sorted(map(str, extra))}"
        )
    missing = TOP_LEVEL_REQUIRED - set(source)
    if missing:
        raise ProgramFormatError(
            f"program is missing required keys: {sorted(missing)}"
        )

    if "version" in source:
        version = _require_int(source["version"], "version")
        if version != 1:
            raise ProgramFormatError(f"unsupported program version: {version}")

    entry = _require_int(source["entry"], "entry")
    slot_count = _require_int(source["slot_count"], "slot_count")
    if slot_count < 1:
        raise ProgramFormatError("slot_count must be >= 1")

    raw_instructions = _require_list(source["instructions"], "instructions")
    if len(raw_instructions) == 0:
        raise ProgramFormatError("instructions must not be empty")

    instructions: list[Instruction] = []
    seen_ids: set[int] = set()
    for index, raw in enumerate(raw_instructions):
        where = f"instructions[{index}]"
        if not isinstance(raw, Mapping):
            raise ProgramFormatError(f"{where} must be an object")
        if "op" not in raw:
            raise ProgramFormatError(f"{where} is missing 'op'")
        op = raw["op"]
        if not isinstance(op, str) or op not in ALL_OPS:
            raise ProgramFormatError(f"{where} has unsupported op: {op!r}")
        where = f"instructions[{index}] (op={op})"

        if op == EXIT_OP and "next" in raw:
            raise ProgramFormatError(f"{where} exit must not declare successors")

        payload = _OP_FIELDS[op]
        allowed = {"id", "op"} | set(payload) | set(_EXTRA_KEYS.get(op, ()))
        if op in _ALLOW_NEXT_OPS:
            allowed.add("next")
        rejected = set(raw) - allowed
        if rejected:
            raise ProgramFormatError(
                f"{where} has unsupported keys: {sorted(map(str, rejected))}"
            )

        for name in ("id", *payload):
            if name not in raw:
                raise ProgramFormatError(f"{where} is missing '{name}'")

        iid = _require_int(raw["id"], f"{where} id")
        if iid < 0:
            raise ProgramFormatError(f"{where} id must be >= 0")
        if iid in seen_ids:
            raise ProgramFormatError(f"duplicate instruction id {iid}")
        seen_ids.add(iid)

        handle = slot = to = None
        if "handle" in payload:
            handle = _require_int(raw["handle"], f"{where} handle")
            if handle < 0:
                raise ProgramFormatError(f"{where} handle must be >= 0")
        if "slot" in payload:
            slot = _require_int(raw["slot"], f"{where} slot")
            if not 0 <= slot < slot_count:
                raise ProgramFormatError(
                    f"{where} slot {slot} out of range 0..{slot_count - 1}"
                )
        if "to" in payload:
            to = _require_int(raw["to"], f"{where} to")
            if not 0 <= to < slot_count:
                raise ProgramFormatError(
                    f"{where} target slot {to} out of range 0..{slot_count - 1}"
                )

        if op == EXIT_OP:
            successors: tuple[int, ...] = ()
        else:
            if "next" not in raw:
                raise ProgramFormatError(f"{where} is missing 'next'")
            raw_next = _require_list(raw["next"], f"{where} next")
            expected = SUCCESSOR_COUNT[op]
            if len(raw_next) != expected:
                raise ProgramFormatError(
                    f"{where} requires exactly {expected} successor(s), "
                    f"got {len(raw_next)}"
                )
            successors = tuple(
                _require_int(item, f"{where} next entry") for item in raw_next
            )
            if len(set(successors)) != len(successors):
                raise ProgramFormatError(f"{where} has duplicate successors")
            for sid in successors:
                if sid < 0:
                    raise ProgramFormatError(f"{where} successor id must be >= 0")

        guard = None
        if "guard" in raw:
            if not isinstance(raw["guard"], bool):
                raise ProgramFormatError(f"{where} guard must be a boolean")
            guard = raw["guard"]

        instructions.append(
            Instruction(
                id=iid,
                op=op,
                handle=handle,
                slot=slot,
                to=to,
                next=successors,
                guard=guard,
            )
        )

    by_id = {instr.id: instr for instr in instructions}

    if entry not in by_id:
        raise ProgramFormatError(f"entry id {entry} does not exist")
    for instr in instructions:
        for sid in instr.next:
            if sid not in by_id:
                raise ProgramFormatError(
                    f"instruction {instr.id} points to unknown instruction {sid}"
                )
    if not any(instr.op == EXIT_OP for instr in instructions):
        raise ProgramFormatError("program declares no exit instruction")

    return Program(
        entry=entry,
        slot_count=slot_count,
        instructions=tuple(instructions),
        by_id=by_id,
    )


def load_program(path: str) -> Program:
    """Load and validate a program from a JSON file (no execution happens)."""

    import json

    with open(path, "r", encoding="utf-8") as handle:
        try:
            document = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ProgramFormatError(f"invalid JSON: {exc}") from exc
    return parse_program(document)
