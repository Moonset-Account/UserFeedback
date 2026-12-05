"""expr_eval — exact rational interval expression evaluator.

Supports addition, minimum and strict greater-than threshold queries over
shared input operators with layered, branching rational interval refinements
and minimax cost-aware read planning.

Quick start
-----------
>>> from fractions import Fraction
>>> from expr_eval import (
...     InputSpec, LayerBranch, Interval, Evaluator, ScriptedRevealer,
...     input_ref, add, min_expr,
... )
>>> x = InputSpec("x", (0, 10), [
...     LayerBranch((4, 6), cost=1),
...     LayerBranch((6, 8), cost=2),
... ])
>>> ev = Evaluator([x])
>>> result = ev.query(input_ref("x"), 5, revealer=ScriptedRevealer({"x": [1]}))
>>> result.verdict.value
'true'
>>> result.cost
Fraction(2, 1)
"""

from __future__ import annotations

from .ast import (
    Add,
    Const,
    Expr,
    GreaterThan,
    InputRef,
    Min,
    as_expr,
    add,
    collect_input_ids,
    constant,
    gt,
    input_ref,
    min_expr,
    propagate,
)
from .evaluator import Evaluator
from .intervals import Interval, add_intervals, min_intervals, to_fraction
from .planner import (
    ActionScore,
    BranchScore,
    MinimaxPlanner,
    NextReadPlan,
    StateKey,
)
from .refinement import InputSpec, LayerBranch, branches_at, coerce_branch, interval_at
from .revealers import (
    AdversarialRevealer,
    RandomRevealer,
    Revealer,
    ScriptedRevealer,
    select_branch,
)
from .verdict import QueryResult, ReadRecord, Verdict, decide

__version__ = "1.0.0"

__all__ = [
    # intervals
    "Interval",
    "add_intervals",
    "min_intervals",
    "to_fraction",
    # AST
    "Expr",
    "InputRef",
    "Const",
    "Add",
    "Min",
    "GreaterThan",
    "as_expr",
    "input_ref",
    "constant",
    "add",
    "min_expr",
    "gt",
    "collect_input_ids",
    "propagate",
    # refinement model
    "InputSpec",
    "LayerBranch",
    "coerce_branch",
    "branches_at",
    "interval_at",
    # verdict / results
    "Verdict",
    "decide",
    "ReadRecord",
    "QueryResult",
    # planning
    "MinimaxPlanner",
    "NextReadPlan",
    "ActionScore",
    "BranchScore",
    "StateKey",
    # execution / revealers
    "Evaluator",
    "Revealer",
    "ScriptedRevealer",
    "RandomRevealer",
    "AdversarialRevealer",
    "select_branch",
    "__version__",
]
