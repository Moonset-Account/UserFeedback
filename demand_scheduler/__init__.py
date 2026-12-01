"""demand_scheduler — notification-branched minimax scheduling for a
data-centre room with time-of-use tariffs, discrete battery and a sliding
three-segment demand charge.

Public API::

    from demand_scheduler import (
        make_problem, make_notice, BatterySpec, Scenario,
        solve, solve_clairvoyant, evaluate_sequence, evaluate_tree_policy,
        demand_peak, demand_charge, window_reports,
        brute_force_optimum, build_showcase_problem, run_showcase,
        Problem, Solution, InfeasibleError, ValidationError, SchedulerError,
    )

The solver uses only the Python standard library and exact ``Fraction``
arithmetic internally.
"""

from .demand import (
    WINDOW_LENGTH,
    WindowReport,
    demand_charge,
    demand_peak,
    window_reports,
)
from .engine import (
    evaluate_sequence,
    evaluate_tree_policy,
    solve,
    solve_clairvoyant,
)
from .bruteforce import brute_force_optimum
from .model import (
    BatterySpec,
    InfeasibleError,
    Notice,
    Problem,
    Scenario,
    SchedulerError,
    ValidationError,
    grid_draw_for_u,
    make_notice,
    make_problem,
)
from .showcase import build_showcase_problem, run_showcase
from .solution import (
    ActionRow,
    ClairvoyantResult,
    ScenarioResult,
    Solution,
    SolverStats,
)
from .tree import InfoNode, InfoTree, build_tree

__version__ = "1.0.0"

__all__ = [
    # entry points
    "solve",
    "solve_clairvoyant",
    "evaluate_sequence",
    "evaluate_tree_policy",
    "brute_force_optimum",
    "build_showcase_problem",
    "run_showcase",
    # construction
    "make_problem",
    "make_notice",
    "BatterySpec",
    "Notice",
    "Scenario",
    "Problem",
    # demand
    "window_reports",
    "demand_peak",
    "demand_charge",
    "WindowReport",
    "WINDOW_LENGTH",
    # results / tree
    "Solution",
    "ActionRow",
    "ScenarioResult",
    "ClairvoyantResult",
    "SolverStats",
    "InfoTree",
    "InfoNode",
    "build_tree",
    "grid_draw_for_u",
    # errors
    "SchedulerError",
    "ValidationError",
    "InfeasibleError",
    "__version__",
]
