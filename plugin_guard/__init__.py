"""Pre-load verifier for restricted-plugin instruction maps.

The verifier answers one question before a plugin is loaded: *does every
reachable execution path keep the handle/borrow discipline?*  It never
executes the plugin, never dereferences a buffer, and its input schema has no
field able to carry a buffer address.

Public API
----------
``parse_program(document)``  validate a decoded JSON document -> ``Program``
``load_program(path)``       read + validate a JSON file -> ``Program``
``analyze(program)``         ownership/borrow analysis -> ``Verdict``
``analyze_source(document)`` parse + analyze in one step
``format_verdict(verdict)``  one-line human-readable verdict
``ProgramFormatError``       raised for schema violations
``AnalysisLimitError``       raised (fail closed) if analysis exceeds its budget
``Acceptance``, ``Rejection``, ``Violation``  verdict value objects
``RULE_MESSAGES``            maps rule id -> explanation
"""

from .model import (
    Instruction,
    Program,
    ProgramFormatError,
    load_program,
    parse_program,
)
from .analysis import (
    AnalysisLimitError,
    Acceptance,
    Rejection,
    RULE_MESSAGES,
    Verdict,
    Violation,
    analyze,
    analyze_source,
    format_verdict,
)

__all__ = [
    "Acceptance",
    "AnalysisLimitError",
    "Instruction",
    "Program",
    "ProgramFormatError",
    "RULE_MESSAGES",
    "Rejection",
    "Verdict",
    "Violation",
    "analyze",
    "analyze_source",
    "format_verdict",
    "load_program",
    "parse_program",
]

__version__ = "1.0.0"
