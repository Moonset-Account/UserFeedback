"""External tape-merge planner, crash-safe replayer, and independent verifier.

Public API
----------
``plan_merge(segments, tape_count=4, read_only=())``
    Exact optimal plan under the lexicographic objective
    ``(copied bytes, output loads)``.
``plan_tapes(tapes, tape_count=None, read_only=())``
    Convenience wrapper taking ``[[[(key, seq), ...], ...], ...]``.
``load(path)`` / ``load_text(path)`` / ``load_json(path)``
    Parse synthetic fixtures.
``Replayer(plan, root, ...).run()`` / ``replay_until_quiescent(...)``
    Crash-safe replay with injectable power loss.
``validate_plan(plan)`` / ``brute_force_best(...)``
    Independent rule checker and exhaustive optimum for cross-checking.

See ``README.md`` for the model, CLI, and the verified scenarios.
"""

from .fixture import Fixture, load, load_json, load_text
from .model import (
    NO_EMPTY_TAPE,
    NO_PLAN,
    OK,
    CatalogEntry,
    Evaluation,
    Infeasibility,
    MergeGroup,
    Pass,
    Plan,
    PlanError,
    Record,
    Segment,
    Step,
    TapeSpec,
    stable_merge,
)
from .planner import plan_merge, plan_tapes
from .replay import (
    CrashInjected,
    ReplayError,
    ReplayResult,
    Replayer,
    recover,
    replay_until_quiescent,
)
from .verify import VerificationError, brute_force_best, validate_plan

__all__ = [
    "NO_EMPTY_TAPE",
    "NO_PLAN",
    "OK",
    "CatalogEntry",
    "CrashInjected",
    "Evaluation",
    "Fixture",
    "Infeasibility",
    "MergeGroup",
    "Pass",
    "Plan",
    "PlanError",
    "Record",
    "ReplayError",
    "ReplayResult",
    "Replayer",
    "Segment",
    "Step",
    "TapeSpec",
    "VerificationError",
    "brute_force_best",
    "load",
    "load_json",
    "load_text",
    "plan_merge",
    "plan_tapes",
    "recover",
    "replay_until_quiescent",
    "stable_merge",
    "validate_plan",
]
