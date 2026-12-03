"""Access-path planner for tables with partial indexes.

Public API
----------
Core semantics:
    Tri, tri_not, tri_and, tri_or
    parse_predicate
    eval3, render

Input model:
    Column, Parameter, IndexSpec, PlannerConfig

Planning:
    Planner, plan_access_paths
    Plan, PlanResult, CombinationReport, Witness

Concrete verification:
    ConcreteTable, make_table, boundary_table, random_legal_table
    iter_bindings, all_bindings, critical_bindings, verification_bindings
    VerificationReport, PlanExecution, BindingCheck

Evidence:
    CounterexampleSolver, evaluate_evidence
"""

from __future__ import annotations

from .evaluator import ValSet, eval3, possible_tris
from .execution import (
    BindingCheck,
    ConcreteTable,
    IllegalRowError,
    PlanExecution,
    VerificationReport,
    all_bindings,
    boundary_table,
    critical_bindings,
    critical_values,
    iter_bindings,
    make_table,
    random_legal_table,
    verification_bindings,
)
from .expressions import (
    And,
    ColumnRef,
    Compare,
    IsNull,
    Literal,
    Not,
    NullLiteral,
    Or,
    ParamRef,
    render,
)
from .model import (
    CombinationReport,
    IndexSpec,
    Parameter,
    Plan,
    PlanResult,
    PlannerConfig,
    Column,
    Witness,
)
from .parser import ParseError, parse_predicate
from .planner import Planner, plan_access_paths
from .solver import CounterexampleSolver, evaluate_evidence
from .trivalue import Tri, tri_and, tri_not, tri_or

__all__ = [
    # 3VL
    "Tri",
    "tri_not",
    "tri_and",
    "tri_or",
    # AST / parsing / evaluation
    "parse_predicate",
    "ParseError",
    "eval3",
    "render",
    "ValSet",
    "possible_tris",
    "ColumnRef",
    "ParamRef",
    "Literal",
    "NullLiteral",
    "IsNull",
    "Compare",
    "Not",
    "And",
    "Or",
    # model
    "Column",
    "Parameter",
    "IndexSpec",
    "PlannerConfig",
    "Witness",
    "CombinationReport",
    "Plan",
    "PlanResult",
    # planning
    "Planner",
    "plan_access_paths",
    "CounterexampleSolver",
    "evaluate_evidence",
    # execution / verification / synthetic data
    "ConcreteTable",
    "IllegalRowError",
    "make_table",
    "boundary_table",
    "random_legal_table",
    "iter_bindings",
    "all_bindings",
    "critical_bindings",
    "critical_values",
    "verification_bindings",
    "VerificationReport",
    "PlanExecution",
    "BindingCheck",
]

__version__ = "1.0.0"
