"""Core data model: instructions, local-slot declarations, exception
ranges, programs and stack-map frames.

The canonical program is a **flat ordered list of labeled instructions**.
A label attached to an instruction marks the entry of a basic block (the
stack-map point).  The :meth:`Program.from_spec` constructor also accepts a
convenient ``blocks`` mapping (``label -> instructions``) which is lowered
to the flat representation.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .errors import ProgramSpecError
from .types import INT, THROWABLE_NAME, RefType, Type, TypeHierarchy, parse_type

# ---------------------------------------------------------------------------
# Opcode names (the "given stack effects" live in analyzer.OP_EFFECTS)
# ---------------------------------------------------------------------------

OP_ICONST = "iconst"
OP_IADD = "iadd"
OP_ISUB = "isub"
OP_IMUL = "imul"
OP_IDIV = "idiv"
OP_IREM = "irem"
OP_INEG = "ineg"

#: conditional jumps consuming one int (compare against zero)
IF_ZERO_OPS = {
    "ifeq": "eq",
    "ifne": "ne",
    "iflt": "lt",
    "ifle": "le",
    "ifgt": "gt",
    "ifge": "ge",
}
#: conditional jumps consuming two ints
IF_CMP_OPS = {
    "if_icmpeq": "eq",
    "if_icmpne": "ne",
    "if_icmplt": "lt",
    "if_icmple": "le",
    "if_icmpgt": "gt",
    "if_icmpge": "ge",
}
CONDITIONAL_OPS = frozenset(IF_ZERO_OPS) | frozenset(IF_CMP_OPS)
OP_GOTO = "goto"

OP_NEW = "new"

OP_ILOAD = "iload"
OP_ISTORE = "istore"
OP_ALOAD = "aload"
OP_ASTORE = "astore"
LOAD_STORE_OPS = {OP_ILOAD, OP_ISTORE, OP_ALOAD, OP_ASTORE}

OP_CALL = "call"

OP_RETURN = "return"
OP_IRETURN = "ireturn"
OP_ARETURN = "areturn"
RETURN_OPS = frozenset({OP_RETURN, OP_IRETURN, OP_ARETURN})

#: Opcodes that may raise an exception through an exception edge.
THROWING_OPS = frozenset({OP_CALL})


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------

class LocalStatus:
    UNWRITTEN = "unwritten"
    WRITTEN = "written"
    MIXED = "mixed"


@dataclass(frozen=True)
class LocalState:
    """Abstract state of one local slot at a program point.

    * ``unwritten`` -- no path reaching this point has executed a store to
      the slot;
    * ``written``    -- every reaching path has written the slot, and
      ``type`` is the merged type of the stored values;
    * ``mixed``      -- some reaching paths wrote the slot and some did not
      (definite-assignment failure if the slot is read).
    """

    status: str
    type: Type | None = None

    @property
    def definitely_written(self) -> bool:
        return self.status == LocalStatus.WRITTEN

    def to_spec(self) -> str | None:
        if self.status == LocalStatus.WRITTEN and self.type is not None:
            return str(self.type)
        return self.status


UNWRITTEN = LocalState(LocalStatus.UNWRITTEN)
MIXED = LocalState(LocalStatus.MIXED)


def written(t: Type) -> LocalState:
    return LocalState(LocalStatus.WRITTEN, t)


@dataclass(frozen=True)
class Frame:
    """An entry stack map: per-slot local states plus the operand stack.

    ``stack`` is ordered bottom-first (index 0 is the deepest operand).
    """

    locals: tuple[LocalState, ...] = ()
    stack: tuple[Type, ...] = ()

    def push(self, t: Type) -> "Frame":
        return dataclasses.replace(self, stack=self.stack + (t,))

    def pop(self, n: int) -> tuple[tuple[Type, ...], "Frame"]:
        """Pop ``n`` values from the top.

        Returns the popped types in top-first order and the new frame.
        """
        if n > len(self.stack):
            raise IndexError("stack underflow")
        popped = self.stack[len(self.stack) - n :]
        return tuple(reversed(popped)), dataclasses.replace(
            self, stack=self.stack[: len(self.stack) - n]
        )

    def top(self) -> Type:
        return self.stack[-1]


# ---------------------------------------------------------------------------
# Program elements
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Instruction:
    """One labeled instruction.

    Only the fields relevant to ``op`` are used.  Type-bearing operands are
    :class:`~stackmap.types.Type` instances after normalization.
    """

    op: str
    label: str | None = None
    target: str | None = None
    #: callee name for ``call`` instructions (informational; not a CFG edge)
    callee: str | None = None
    slot: int | None = None
    type: Type | None = None
    value: int | None = None
    args: tuple[Type, ...] = ()
    result: Type | None = None
    throws: Type | None = None
    #: original index in the flat instruction list (filled by Program)
    index: int = -1

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"op": self.op}
        if self.label is not None:
            d["label"] = self.label
        if self.target is not None:
            d["target"] = self.target
        if self.callee is not None:
            d["callee"] = self.callee
        if self.slot is not None:
            d["slot"] = self.slot
        if self.type is not None:
            d["type"] = str(self.type)
        if self.value is not None:
            d["value"] = self.value
        if self.args:
            d["args"] = [str(t) for t in self.args]
        if self.result is not None:
            d["result"] = str(self.result)
        if self.throws is not None:
            d["throws"] = str(self.throws)
        return d


@dataclass(frozen=True)
class LocalDecl:
    """Declaration of one local slot.

    ``type`` is the declared static type of the slot (the store constraint);
    ``initial=True`` means the slot is initialized at method entry (e.g. a
    parameter) and therefore counts as written on every entry path.
    """

    index: int
    type: Type | None = None
    initial: bool = False


@dataclass(frozen=True)
class ExceptionRange:
    """An exception-handler region.

    The protected instruction span is the half-open global index interval
    ``[start_index, end_index)`` resolved from the ``start``/``end`` labels
    (JVM exception-table convention: start inclusive, end exclusive).

    ``catch_type=None`` means a catch-all handler (matches every thrown
    type).  Ranges are tried in declaration (``order``) order; the first
    range whose span contains the throwing instruction and whose catch type
    matches the thrown type wins.
    """

    start: str
    end: str
    handler: str
    catch_type: Type | None = None
    order: int = 0


@dataclass
class Program:
    entry: str
    instructions: tuple[Instruction, ...]
    local_decls: tuple[LocalDecl, ...]
    hierarchy: TypeHierarchy
    ranges: tuple[ExceptionRange, ...] = ()
    return_type: Type | None = None

    # -- construction -------------------------------------------------------
    @classmethod
    def from_spec(cls, spec: Mapping[str, Any]) -> "Program":
        """Build a :class:`Program` from a JSON-friendly mapping.

        See README.md for the full schema.
        """
        if not isinstance(spec, Mapping):
            raise ProgramSpecError("program spec must be a mapping")

        hierarchy = _build_hierarchy(spec.get("hierarchy"))
        local_decls = _build_locals(spec.get("locals"))
        return_type = parse_type(spec["return_type"]) if spec.get("return_type") else None

        instructions = _build_instructions(spec, hierarchy)
        if not instructions:
            raise ProgramSpecError("program must contain at least one instruction")

        entry = spec.get("entry")
        if entry is None:
            # The program starts at instruction 0.  If it carries a label, that
            # label names the entry block; otherwise the unlabeled prefix is
            # the implicit entry block called "entry".
            entry = instructions[0].label or "entry"
        if not isinstance(entry, str) or not entry:
            raise ProgramSpecError("entry label must be a non-empty string")

        labels = [ins.label for ins in instructions if ins.label is not None]
        if len(labels) != len(set(labels)):
            dupes = sorted({l for l in labels if labels.count(l) > 1})
            raise ProgramSpecError(f"duplicate instruction labels: {dupes}")
        label_set = set(labels)
        implicit_entry = instructions[0].label is None
        if entry not in label_set and not (entry == "entry" and implicit_entry):
            raise ProgramSpecError(
                f"entry label {entry!r} is not attached to any instruction"
            )
        # Execution begins at instruction 0: the entry block is the label on
        # the first instruction, or the implicit unlabeled prefix ("entry").
        if instructions[0].label is not None:
            if entry != instructions[0].label:
                raise ProgramSpecError(
                    f"entry {entry!r} must be the label on the first instruction "
                    f"({instructions[0].label!r}); label the real entry point or "
                    "omit 'entry'"
                )
        elif entry != "entry":
            raise ProgramSpecError(
                f"entry {entry!r} cannot be the first block because instruction 0 "
                "is unlabeled; omit 'entry' to use the implicit 'entry' block or "
                "put a label on the first instruction"
            )

        ranges = _build_ranges(spec.get("handlers", spec.get("exception_ranges", ())), label_set)

        # Validate jump targets now (graph construction needs them).  Only
        # control-flow opcodes use ``target`` as a CFG label; a call's
        # callee name lives in ``callee``.
        jump_ops = CONDITIONAL_OPS | {OP_GOTO}
        for ins in instructions:
            if ins.op in jump_ops and ins.target is not None:
                if ins.target not in label_set and not (
                    ins.target == "entry" and implicit_entry
                ):
                    raise ProgramSpecError(
                        f"instruction {ins.op} at label {ins.label!r} targets "
                        f"unknown label {ins.target!r}"
                    )
        for r in ranges:
            for name, where in ((r.start, "start"), (r.end, "end"), (r.handler, "handler")):
                if name not in label_set and not (name == "entry" and implicit_entry):
                    raise ProgramSpecError(
                        f"exception range {where} label {name!r} is unknown"
                    )

        return cls(
            entry=entry,
            instructions=instructions,
            local_decls=tuple(local_decls),
            hierarchy=hierarchy,
            ranges=tuple(ranges),
            return_type=return_type,
        )

    @classmethod
    def from_blocks(
        cls,
        blocks: Mapping[str, Sequence[Instruction | Mapping[str, Any]]],
        *,
        locals: Any = None,
        hierarchy: Any = None,
        handlers: Sequence[Mapping[str, Any] | ExceptionRange] = (),
        entry: str | None = None,
        return_type: Any = None,
    ) -> "Program":
        """Convenience constructor from an ordered ``label -> instructions`` map."""
        spec: dict[str, Any] = {"blocks": blocks}
        if locals is not None:
            spec["locals"] = locals
        if hierarchy is not None:
            spec["hierarchy"] = hierarchy
        if handlers:
            spec["handlers"] = handlers
        if entry is not None:
            spec["entry"] = entry
        if return_type is not None:
            spec["return_type"] = return_type
        return cls.from_spec(spec)

    # -- derived views ------------------------------------------------------
    @property
    def local_count(self) -> int:
        return len(self.local_decls)

    def local_decl(self, slot: int) -> LocalDecl | None:
        for decl in self.local_decls:
            if decl.index == slot:
                return decl
        return None

    def label_index(self) -> dict[str, int]:
        """Map each label to the flat instruction index carrying it."""
        return {ins.label: ins.index for ins in self.instructions if ins.label is not None}

    def to_spec(self) -> dict[str, Any]:
        """Round-trippable JSON-friendly spec (without hierarchy details loss)."""
        return {
            "entry": self.entry,
            "instructions": [ins.to_dict() for ins in self.instructions],
            "locals": [
                {
                    "index": d.index,
                    "type": str(d.type) if d.type else None,
                    "initial": d.initial,
                }
                for d in self.local_decls
            ],
            "hierarchy": {
                name: self.hierarchy.parent(name)
                for name in self.hierarchy.all_names()
            },
            "handlers": [
                {
                    "start": r.start,
                    "end": r.end,
                    "handler": r.handler,
                    "type": str(r.catch_type) if r.catch_type else None,
                }
                for r in self.ranges
            ],
            "return_type": str(self.return_type) if self.return_type else None,
        }


# ---------------------------------------------------------------------------
# Spec normalization helpers
# ---------------------------------------------------------------------------

def _build_hierarchy(spec: Any) -> TypeHierarchy:
    if spec is None:
        return TypeHierarchy({}, strict_tree=False)
    if isinstance(spec, TypeHierarchy):
        return spec
    if isinstance(spec, Mapping):
        parents: dict[str, str | None] = {}
        for sub, sup in spec.items():
            parents[str(sub)] = None if sup is None else str(sup)
        return TypeHierarchy(parents, strict_tree=True)
    if isinstance(spec, Sequence) and not isinstance(spec, (str, bytes)):
        parents = {}
        for pair in spec:
            if isinstance(pair, Mapping):
                sub = pair.get("sub") or pair.get("child") or pair.get("name")
                sup = pair.get("super") or pair.get("parent")
            else:
                if len(pair) != 2:
                    raise ProgramSpecError(f"hierarchy pair must be [sub, super]: {pair!r}")
                sub, sup = pair
            parents[str(sub)] = None if sup is None else str(sup)
        return TypeHierarchy(parents, strict_tree=True)
    raise ProgramSpecError(f"unsupported hierarchy specification: {spec!r}")


def _build_locals(spec: Any) -> list[LocalDecl]:
    if spec is None:
        return []
    if isinstance(spec, int):
        if spec < 0:
            raise ProgramSpecError("local slot count must be non-negative")
        return [LocalDecl(index=i) for i in range(spec)]
    if isinstance(spec, Mapping):
        decls: list[LocalDecl] = []
        for key, val in spec.items():
            idx = int(key)
            decls.append(_parse_local_decl(idx, val))
        return sorted(decls, key=lambda d: d.index)
    if isinstance(spec, Sequence) and not isinstance(spec, (str, bytes)):
        return [_parse_local_decl(i, val) for i, val in enumerate(spec)]
    raise ProgramSpecError(f"unsupported locals specification: {spec!r}")


def _parse_local_decl(index: int, val: Any) -> LocalDecl:
    if val is None:
        return LocalDecl(index=index)
    if isinstance(val, LocalDecl):
        return dataclasses.replace(val, index=index)
    if isinstance(val, Type):
        return LocalDecl(index=index, type=val)
    if isinstance(val, str):
        return LocalDecl(index=index, type=parse_type(val))
    if isinstance(val, Mapping):
        t = val.get("type") or val.get("declared")
        return LocalDecl(
            index=index,
            type=parse_type(t) if t is not None else None,
            initial=bool(val.get("initial", val.get("initialized", False))),
        )
    raise ProgramSpecError(f"unsupported local declaration at slot {index}: {val!r}")


def parse_descriptor(descriptor: str) -> tuple[tuple[Type, ...], Type | None]:
    """Parse a tiny JVM-style method descriptor.

    Grammar: ``'(' {type} ')' ret`` where ``type`` is ``I`` (int) or
    ``L<name>;`` (reference) and ``ret`` is ``V`` (void), ``I`` or
    ``L<name>;``.  Returns ``(arg_types_bottom_first, result_type_or_None)``.
    """
    if not isinstance(descriptor, str) or not descriptor.startswith("("):
        raise ProgramSpecError(f"invalid method descriptor: {descriptor!r}")
    try:
        close = descriptor.index(")")
    except ValueError as exc:
        raise ProgramSpecError(f"invalid method descriptor (missing ')'): {descriptor!r}") from exc

    def parse_types(text: str, pos: int) -> tuple[tuple[Type, ...], int]:
        types: list[Type] = []
        while pos < len(text):
            c = text[pos]
            if c == "I":
                types.append(INT)
                pos += 1
            elif c == "L":
                end = text.index(";", pos)
                name = text[pos + 1 : end]
                types.append(RefType(name))
                pos = end + 1
            else:
                raise ProgramSpecError(f"bad descriptor type char {c!r} in {descriptor!r}")
        return tuple(types), pos

    args, _ = parse_types(descriptor[1:close], 0)
    rest = descriptor[close + 1 :]
    if rest == "V":
        result: Type | None = None
    elif rest == "I":
        result = INT
    elif rest.startswith("L") and rest.endswith(";"):
        result = RefType(rest[1:-1])
    else:
        raise ProgramSpecError(f"invalid descriptor return type {rest!r} in {descriptor!r}")
    return args, result


def _build_instructions(spec: Mapping[str, Any], hierarchy: TypeHierarchy) -> tuple[Instruction, ...]:
    raw: Sequence[Any]
    if "instructions" in spec and spec["instructions"] is not None:
        raw = spec["instructions"]
        if isinstance(raw, Mapping):
            raise ProgramSpecError("'instructions' must be a list")
    elif "blocks" in spec and spec["blocks"] is not None:
        raw = _flatten_blocks(spec["blocks"])
    else:
        raise ProgramSpecError("program spec needs 'instructions' or 'blocks'")

    out: list[Instruction] = []
    for i, item in enumerate(raw):
        if isinstance(item, Instruction):
            ins = item
            if ins.index == -1:
                ins = dataclasses.replace(ins, index=i)
        elif isinstance(item, Mapping):
            ins = _parse_instruction(item, i)
        else:
            raise ProgramSpecError(f"instruction #{i} must be a mapping or Instruction")
        out.append(ins)
    return tuple(out)


def _flatten_blocks(blocks: Any) -> list[dict[str, Any]]:
    if not isinstance(blocks, Mapping):
        raise ProgramSpecError("'blocks' must be a mapping of label -> instruction list")
    flat: list[dict[str, Any]] = []
    for label, body in blocks.items():
        if not isinstance(body, Sequence) or isinstance(body, (str, bytes)):
            raise ProgramSpecError(f"block {label!r} must be a list of instructions")
        for j, item in enumerate(body):
            if isinstance(item, Instruction):
                d = item.to_dict()
            elif isinstance(item, Mapping):
                d = dict(item)
            else:
                raise ProgramSpecError(f"block {label!r} instruction #{j} invalid")
            if j == 0:
                existing = d.get("label")
                if existing is not None and existing != label:
                    raise ProgramSpecError(
                        f"block {label!r} first instruction carries label {existing!r}"
                    )
                d["label"] = label
            flat.append(d)
    return flat


def _parse_instruction(d: Mapping[str, Any], index: int) -> Instruction:
    op = d.get("op") or d.get("mnemonic")
    if not isinstance(op, str) or not op:
        raise ProgramSpecError(f"instruction #{index} missing 'op'")

    label = d.get("label")
    target = d.get("target", d.get("to", d.get("jump")))
    callee = d.get("callee", d.get("method", d.get("function")))
    slot = d.get("slot", d.get("index", d.get("local")))
    value = d.get("value", d.get("const"))

    tspec = d.get("type")
    itype = parse_type(tspec) if tspec is not None else None

    args: tuple[Type, ...] = ()
    result: Type | None = None
    if "descriptor" in d and d["descriptor"] is not None:
        args, result = parse_descriptor(str(d["descriptor"]))
    if d.get("args") is not None:
        raw_args = d["args"]
        if isinstance(raw_args, str):
            args, _ = parse_descriptor(raw_args)
        else:
            args = tuple(parse_type(a) for a in raw_args)
    if d.get("result") is not None:
        result = parse_type(d["result"])
    elif d.get("returns") is not None:
        result = parse_type(d["returns"])

    throws: Type | None = None
    if d.get("throws") is not None:
        throws = parse_type(d["throws"])
    elif op == OP_CALL:
        throws = RefType(THROWABLE_NAME)

    if slot is not None and not isinstance(slot, int):
        try:
            slot = int(slot)
        except (TypeError, ValueError) as exc:
            raise ProgramSpecError(f"instruction #{index} slot must be an int") from exc
    if value is not None and not isinstance(value, int):
        raise ProgramSpecError(f"instruction #{index} value must be an int")

    return Instruction(
        op=op,
        label=label if isinstance(label, str) else None,
        target=target if isinstance(target, str) else None,
        callee=callee if isinstance(callee, str) else None,
        slot=slot,
        type=itype,
        value=value,
        args=args,
        result=result,
        throws=throws,
        index=index,
    )


def _build_ranges(raw: Any, label_set: set[str]) -> list[ExceptionRange]:
    if raw is None:
        return []
    if isinstance(raw, ExceptionRange):
        return [dataclasses.replace(raw, order=0)]
    if isinstance(raw, Mapping):
        raw = [raw]
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise ProgramSpecError("'handlers' must be a list of range mappings")
    ranges: list[ExceptionRange] = []
    for order, item in enumerate(raw):
        if isinstance(item, ExceptionRange):
            ranges.append(dataclasses.replace(item, order=order))
            continue
        if not isinstance(item, Mapping):
            raise ProgramSpecError(f"handler range #{order} must be a mapping")
        start = item.get("start") or item.get("from")
        end = item.get("end") or item.get("to")
        handler = item.get("handler") or item.get("target") or item.get("catch")
        if not all(isinstance(x, str) for x in (start, end, handler)):
            raise ProgramSpecError(
                f"handler range #{order} needs string start/end/handler labels"
            )
        catch = item.get("type", item.get("catch_type", item.get("exception")))
        catch_type = parse_type(catch) if catch is not None else None
        ranges.append(
            ExceptionRange(
                start=start,
                end=end,
                handler=handler,
                catch_type=catch_type,
                order=order,
            )
        )
    return ranges
