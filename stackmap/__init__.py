"""stackmap — load-time bytecode stack-map verification library.

Public API
----------
``verify(program)``
    Verify a :class:`~stackmap.model.Program` or a JSON-friendly spec mapping;
    return ``{label: Frame}`` entry stack maps for every reachable block.
    Raise :class:`~stackmap.errors.VerificationRejected` with path evidence on
    the first conflict.

``analyze(program)`` / ``analyze_program(program)``
    Run the full analysis and return an :class:`~stackmap.analyzer.AnalysisResult`
    containing the fixpoint maps *and* every collected conflict.

``verify_dict(spec)``
    JSON-serializable report for dict/JSON inputs (never raises for
    verification conflicts).

Building programs:
    :class:`~stackmap.model.Program` and
    :meth:`~stackmap.model.Program.from_spec` /
    :meth:`~stackmap.model.Program.from_blocks`, plus
    :class:`~stackmap.model.Instruction`,
    :class:`~stackmap.model.LocalDecl`,
    :class:`~stackmap.model.ExceptionRange`,
    :class:`~stackmap.model.Frame`.

Types:
    :class:`~stackmap.types.Type`, :data:`~stackmap.types.INT`,
    :class:`~stackmap.types.RefType`, :class:`~stackmap.types.TypeHierarchy`.

Errors:
    :class:`~stackmap.errors.StackMapError`,
    :class:`~stackmap.errors.ProgramSpecError`,
    :class:`~stackmap.errors.VerificationRejected`,
    :class:`~stackmap.errors.Conflict`,
    :class:`~stackmap.errors.PathStep`.
"""

from .analyzer import (
    AnalysisResult,
    analyze_program,
    frame_to_dict,
    report_to_dict,
    verify,
    verify_dict,
)
from .errors import (
    Conflict,
    PathStep,
    ProgramSpecError,
    StackMapError,
    VerificationRejected,
)
from .model import (
    ExceptionRange,
    Frame,
    Instruction,
    LocalDecl,
    LocalState,
    Program,
    UNWRITTEN,
    MIXED,
    written,
)
from .types import INT, RefType, Type, TypeHierarchy, parse_type

__version__ = "1.0.0"

__all__ = [
    # entry points
    "verify",
    "analyze_program",
    "verify_dict",
    "frame_to_dict",
    "report_to_dict",
    "AnalysisResult",
    # model
    "Program",
    "Instruction",
    "LocalDecl",
    "ExceptionRange",
    "Frame",
    "LocalState",
    "UNWRITTEN",
    "MIXED",
    "written",
    # types
    "Type",
    "INT",
    "RefType",
    "TypeHierarchy",
    "parse_type",
    # errors
    "StackMapError",
    "ProgramSpecError",
    "VerificationRejected",
    "Conflict",
    "PathStep",
    "__version__",
]


def analyze(program: Program):
    """Alias for :func:`analyze_program`."""
    return analyze_program(program)
