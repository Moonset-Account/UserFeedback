"""Confidential-envelope uniform-visibility optimization.

Public API
----------
``solve(distributions, envelopes, *, mode="integer", denominator=12, budget=None)``
    Unified entry point. ``mode="integer"`` is the exact denominator-share
    solver (pure standard library); ``mode="continuous"`` uses the optional
    SciPy LP.

``solve_integer(...)`` / ``solve_continuous(...)``
    Mode-specific solvers.

``Envelope(capacity, postage)``
    One purchasable envelope type.

``Plan``
    Exact integer-share result with ``shares``, ``probabilities``,
    ``visible`` (per-class exact capacity distributions),
    ``expected_postage`` and ``check()`` / ``report()``.

``verify_plan(plan)``
    Independently recompute and check every constraint.

Exceptions: ``EnvelopePlanError``, ``InputError``, ``InfeasibleError``.
"""

from .solver import (
    Envelope,
    Plan,
    VerificationReport,
    EnvelopePlanError,
    InputError,
    InfeasibleError,
    solve,
    solve_integer,
    verify_plan,
    share_compositions,
    baseline_all_largest,
)

__version__ = "1.0.0"

__all__ = [
    "Envelope",
    "Plan",
    "VerificationReport",
    "EnvelopePlanError",
    "InputError",
    "InfeasibleError",
    "solve",
    "solve_integer",
    "solve_continuous",
    "verify_plan",
    "share_compositions",
    "baseline_all_largest",
    "__version__",
]


def solve_continuous(*args, **kwargs):
    """Lazy wrapper so importing the package never requires scipy."""
    from .continuous import solve_continuous as _solve_continuous

    return _solve_continuous(*args, **kwargs)
