"""A small interpreter for captured continuations and nested resource domains.

Public API
----------
Instructions (``reinterp.model``):
    Nop, Enter, Leave, Capture, Jump, Branch, Label

Program structure:
    Domain(name, enter_hook, leave_hook), Program(instructions, domains)

Execution:
    Interpreter(program).run(max_steps) -> RunResult
    StepLimitExceeded, ContinuationError, RuntimeResourceError,
    ProgramBuildError

Traces:
    render_trace(result) -> str
"""

from .engine import (
    ContinuationError,
    Interpreter,
    RunResult,
    RuntimeResourceError,
    StepLimitExceeded,
)
from .model import (
    Branch,
    Capture,
    Continuation,
    Domain,
    DomainInstance,
    Enter,
    InterpError,
    Jump,
    Label,
    Leave,
    Nop,
    Program,
    ProgramBuildError,
)
from .trace import render_trace

__all__ = [
    "Branch",
    "Capture",
    "Continuation",
    "ContinuationError",
    "Domain",
    "DomainInstance",
    "Enter",
    "InterpError",
    "Interpreter",
    "Jump",
    "Label",
    "Leave",
    "Nop",
    "Program",
    "ProgramBuildError",
    "RunResult",
    "RuntimeResourceError",
    "StepLimitExceeded",
    "render_trace",
]
