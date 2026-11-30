"""Static replay of directory-label changes across rename-only commits.

Public API
----------
``LabelSpace``      ordered confidentiality labels (weakest -> strongest)
``ListFile``        payload identity + optional own label
``ListDir``         directory identity + entry + policy (``inherit``/``default``)
``Layout``          immutable snapshot; resolves payload labels by current path
``Move`` / ``Commit`` / ``Authorization``   replay inputs
``replay(...) -> ReplayResult``    apply commits and audit each one
``load_scenario(dict)``             parse a declarative scenario document
``ReplayError`` / ``LabelError`` / ``UnauthorizedDowngradeError``
"""

from .engine import (
    Authorization,
    Commit,
    CommitAudit,
    FileChange,
    Move,
    ParentIdentityChange,
    PathRebinding,
    ReplayResult,
    UnauthorizedDowngradeError,
    audit_commit,
    apply_commit,
    plan_commit,
    replay,
)
from .errors import LabelError, ReplayError
from .labels import LabelSpace
from .model import (
    DEFAULT,
    INHERIT,
    Entry,
    Layout,
    ListDir,
    ListFile,
    ResolvedLabel,
    Term,
)
from .scenario import load_scenario

__all__ = [
    "LabelSpace",
    "ListFile",
    "ListDir",
    "Layout",
    "Entry",
    "Term",
    "ResolvedLabel",
    "Move",
    "Commit",
    "Authorization",
    "CommitAudit",
    "FileChange",
    "ParentIdentityChange",
    "PathRebinding",
    "ReplayResult",
    "replay",
    "audit_commit",
    "apply_commit",
    "plan_commit",
    "load_scenario",
    "ReplayError",
    "LabelError",
    "UnauthorizedDowngradeError",
    "INHERIT",
    "DEFAULT",
]
