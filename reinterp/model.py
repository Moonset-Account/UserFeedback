"""Instruction model and program construction for the continuation interpreter.

The machine is deliberately small.  A program consists of an ordered list of
*main* instructions and a table of named resource domains, each carrying an
enter hook and a leave hook.  Hooks are themselves short instruction lists
(they may contain ``Nop``, ``Enter``, ``Leave`` and ``Jump``; ``Capture`` is
only valid in the main body).

Instruction set
---------------
Nop
    Do nothing and advance to the next instruction.
Enter(domain, label=None)
    Run the domain's enter hook; only when it returns normally does a new
    domain instance get pushed onto the active resource stack.
Leave(label=None)
    Pop the top instance first, then run that domain's leave hook.
Capture(name, oneshot, label=None)
    Capture the current continuation (the instruction after this one plus a
    snapshot of the current resource stack).  ``oneshot=True`` continuations
    can be restored exactly once.
Jump(continuation, label=None)
    Switch the resource stack to the captured stack using the common-instance
    prefix rule and resume at the captured instruction.
Branch(remaining, target, label=None)
    Bounded branch: while ``remaining`` is positive it is decremented and the
    next instruction is taken from ``target``; at zero it falls through.
Label(name)
    Pseudo-instruction giving a name to its position; it occupies no runtime
    step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class InterpError(Exception):
    """Base class for every error raised by the package."""


class ProgramBuildError(InterpError):
    """The program text (instruction lists / domain table) is malformed."""


# ---------------------------------------------------------------------------
# Instructions
# ---------------------------------------------------------------------------


@dataclass
class Nop:
    label: Optional[str] = None


@dataclass
class Enter:
    domain: str
    label: Optional[str] = None


@dataclass
class Leave:
    label: Optional[str] = None


@dataclass
class Capture:
    name: str
    oneshot: bool = False
    label: Optional[str] = None


@dataclass
class Jump:
    continuation: str
    label: Optional[str] = None


@dataclass
class Branch:
    """Bounded branch.

    Each execution consumes one unit of the bound.  While the bound is
    positive the branch is taken to ``target``; once it reaches zero the
    instruction falls through.  The counter belongs to the instruction, so a
    re-entered program position does not regain the spent budget.
    """

    remaining: int
    target: object = None  # resolved to an int program counter at build time
    label: Optional[str] = None


@dataclass
class Label:
    name: str


# Instructions allowed inside enter / leave hooks.
_HOOK_INSTRUCTIONS = (Nop, Enter, Leave, Jump)


# ---------------------------------------------------------------------------
# Domains and programs
# ---------------------------------------------------------------------------


@dataclass
class Domain:
    """A named nested resource domain with enter / leave hooks."""

    name: str
    enter_hook: List[object] = field(default_factory=list)
    leave_hook: List[object] = field(default_factory=list)


@dataclass
class Continuation:
    """A captured continuation.

    ``stack`` is a snapshot (copy) of the domain-instance stack at capture
    time.  Instances are compared by identity, so only *the same instance*
    counts as part of the common prefix during a later jump.
    """

    name: str
    pc: int
    stack: List["DomainInstance"]
    oneshot: bool
    used: bool = False


@dataclass
class DomainInstance:
    """One concrete activation of a resource domain.

    Re-entering the same domain (even from the same source instruction) always
    creates a fresh instance with a fresh ``id``.
    """

    id: int
    domain: str
    enter_pc: int
    hook_depth: int


class Program:
    """An ordered program plus its domain table, resolved and validated."""

    def __init__(self, instructions: List[object], domains: List[Domain]):
        self._raw_instructions = list(instructions)
        self._raw_domains = list(domains)
        self.instructions: List[object] = []
        self.domains = {}
        self._build()

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        if not isinstance(self._raw_instructions, list) or not self._raw_instructions:
            raise ProgramBuildError("main program must be a non-empty instruction list")

        # Domain table: names must be unique.
        for dom in self._raw_domains:
            if not isinstance(dom, Domain):
                raise ProgramBuildError("domain table entries must be Domain objects")
            if dom.name in self.domains:
                raise ProgramBuildError(f"duplicate domain name: {dom.name!r}")
            self._validate_hook(dom.enter_hook, dom.name, "enter")
            self._validate_hook(dom.leave_hook, dom.name, "leave")
            self.domains[dom.name] = dom

        # First pass: index labels and drop Label pseudo-instructions.
        labels = {}
        concrete: List[object] = []
        seen_captures = set()
        for instr in self._raw_instructions:
            if isinstance(instr, Label):
                if instr.name in labels:
                    raise ProgramBuildError(f"duplicate label: {instr.name!r}")
                labels[instr.name] = len(concrete)
                continue
            concrete.append(instr)

        if not concrete:
            raise ProgramBuildError("main program contains no executable instructions")

        # Second pass: semantic validation and target resolution.
        for pc, instr in enumerate(concrete):
            if isinstance(instr, Enter):
                if instr.domain not in self.domains:
                    raise ProgramBuildError(
                        f"instruction {pc}: unknown domain {instr.domain!r}"
                    )
            elif isinstance(instr, Capture):
                if not instr.name:
                    raise ProgramBuildError(f"instruction {pc}: capture requires a name")
                if instr.name in seen_captures:
                    raise ProgramBuildError(
                        f"instruction {pc}: duplicate continuation name {instr.name!r}"
                    )
                seen_captures.add(instr.name)
            elif isinstance(instr, Jump):
                if not instr.continuation:
                    raise ProgramBuildError(
                        f"instruction {pc}: jump requires a continuation name"
                    )
            elif isinstance(instr, Branch):
                if instr.remaining < 0:
                    raise ProgramBuildError(
                        f"instruction {pc}: branch bound must be non-negative"
                    )
                if instr.target is None:
                    raise ProgramBuildError(
                        f"instruction {pc}: branch requires a target label"
                    )
                if instr.target not in labels:
                    raise ProgramBuildError(
                        f"instruction {pc}: unknown branch target {instr.target!r}"
                    )
                instr.target = labels[instr.target]
            elif not isinstance(instr, Nop | Leave):
                raise ProgramBuildError(
                    f"instruction {pc}: unsupported instruction {type(instr).__name__}"
                )

        # Labeled instruction bookkeeping (informational, used in traces).
        self.instructions = concrete
        self.labels = labels

    def _validate_hook(self, hook: List[object], domain: str, kind: str) -> None:
        if not isinstance(hook, list):
            raise ProgramBuildError(f"domain {domain!r} {kind} hook must be a list")
        for idx, instr in enumerate(hook):
            if isinstance(instr, Label):
                raise ProgramBuildError(
                    f"domain {domain!r} {kind} hook: labels are not allowed in hooks"
                )
            if not isinstance(instr, _HOOK_INSTRUCTIONS):
                raise ProgramBuildError(
                    f"domain {domain!r} {kind} hook instruction {idx}: "
                    f"{type(instr).__name__} is not allowed in hooks"
                )
            if isinstance(instr, Enter) and instr.domain not in self.domains:
                raise ProgramBuildError(
                    f"domain {domain!r} {kind} hook: unknown domain {instr.domain!r}"
                )
            if isinstance(instr, Branch):  # pragma: no cover - defensive
                raise ProgramBuildError("branches are not allowed in hooks")


# Convenience: a hook whose only instruction is Nop, used in tests / builders.
def nop_hook() -> List[object]:
    return [Nop()]
