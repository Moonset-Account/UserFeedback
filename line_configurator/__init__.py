"""line_configurator — exact sub-carrier line configuration.

Public API::

    from line_configurator import (
        PowerTable, Carrier, Band, ConfigProblem, Solution, ConfigError,
        LineConfigurator, solve, solve_exact, solve_bruteforce,
        greedy_solve, greedy_run, compare_strategies,
        configure_payload, load_problem,
        build_counterexample, demo_summary,
    )

The solver maximizes total bits per symbol over integer carrier tiers under
total-power, per-band power, masked-carrier truncation and adjacent-tier
difference constraints, with the stated deterministic tie-breaks.
"""

from .app import (
    Comparison,
    LineConfigurator,
    compare_strategies,
    configure_payload,
    dump_solution,
    load_problem,
    main,
    solve,
)
from .demo import build_counterexample, demo_summary
from .greedy import GreedyReport, GreedyStep, greedy_run, greedy_solve
from .model import Band, Carrier, ConfigError, ConfigProblem, PowerTable, Solution
from .solver import (
    solve_bruteforce,
    solve_exact,
    solve_pareto,
    solve_sparse,
    verify_against_bruteforce,
)

__version__ = "1.0.0"

__all__ = [
    # model
    "PowerTable",
    "Carrier",
    "Band",
    "ConfigProblem",
    "Solution",
    "ConfigError",
    # exact solving
    "solve",
    "solve_exact",
    "solve_sparse",
    "solve_pareto",
    "solve_bruteforce",
    "verify_against_bruteforce",
    # greedy baseline
    "greedy_solve",
    "greedy_run",
    "GreedyReport",
    "GreedyStep",
    # facade / comparison / io
    "LineConfigurator",
    "Comparison",
    "compare_strategies",
    "configure_payload",
    "load_problem",
    "dump_solution",
    "main",
    # canonical counterexample
    "build_counterexample",
    "demo_summary",
    "__version__",
]
