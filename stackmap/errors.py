"""Diagnostic types and path evidence for stack-map verification.

A *conflict* is a well-formedness problem found while checking a program
(e.g. two merge paths disagree on stack height).  Every conflict carries a
concrete ``path`` of blocks/instructions from the program entry to the
point where the conflict was detected, so a rejection is actionable.

``ProgramSpecError`` is raised for inputs that cannot even be compiled into
a control-flow graph (unknown labels, duplicate labels, cyclic hierarchy).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class StackMapError(Exception):
    """Base class for all errors raised by the stack-map library."""


class ProgramSpecError(StackMapError):
    """The verification input is malformed (unknown label, bad hierarchy, ...)."""


@dataclass(frozen=True)
class PathStep:
    """One step of the evidence path from the entry block to a conflict.

    ``block`` is the label of the block being visited.  ``instruction`` is
    the zero-based index of the instruction inside that block (when the step
    points at an instruction / edge site).  ``op`` is that instruction's
    opcode.  ``via`` describes how control leaves the step (``"fallthrough"``,
    ``"goto"``, ``"if_<cond>"``, ``"exception:<handler>"`` ...).
    """

    block: str
    instruction: int | None = None
    op: str | None = None
    via: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "block": self.block,
            "instruction": self.instruction,
            "op": self.op,
            "via": self.via,
            "note": self.note,
        }


# Conflict kinds (stable strings used by the JSON API and tests).
KIND_STACK_HEIGHT = "stack_height_mismatch"
KIND_TYPE_MERGE = "reference_type_conflict"
KIND_TYPE_MISMATCH = "type_mismatch"
KIND_STACK_UNDERFLOW = "stack_underflow"
KIND_UNINITIALIZED_LOCAL = "local_not_definitely_written"
KIND_LOCAL_TYPE = "local_type_mismatch"
KIND_BAD_SLOT = "invalid_local_slot"
KIND_BAD_TARGET = "unknown_target"  # usually a ProgramSpecError
KIND_HANDLER_SELECTION = "handler_conflict"


@dataclass(frozen=True)
class Conflict:
    """A single stack-map conflict with path evidence."""

    kind: str
    message: str
    path: tuple[PathStep, ...] = ()
    block: str | None = None
    instruction: int | None = None
    op: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "block": self.block,
            "instruction": self.instruction,
            "op": self.op,
            "path": [step.to_dict() for step in self.path],
            "details": self.details,
        }


class VerificationRejected(StackMapError):
    """Raised by :func:`stackmap.verify` when a program fails verification.

    The primary (deterministically chosen) conflict is available as
    ``conflict``; ``all_conflicts`` lists every diagnostic collected during
    the analysis.
    """

    def __init__(self, conflict: Conflict, all_conflicts: list[Conflict] | None = None):
        self.conflict = conflict
        self.all_conflicts = list(all_conflicts or [conflict])
        path_text = " -> ".join(
            step.block + (f"#{step.instruction}" if step.instruction is not None else "")
            for step in conflict.path
        )
        super().__init__(f"{conflict.kind}: {conflict.message} | path: {path_text}")
