"""mergekit — constraint-aware three-way merge for branched table snapshots.

Public entry point
------------------
:func:`merge_branches` (alias :func:`merge_snapshots`) takes a
:class:`~mergekit.model.Schema` and three snapshots (baseline, left branch,
right branch) and returns a :class:`~mergekit.solver.MergeReport`.

The stable row id is the outer mapping key (or ``_rid`` in record form);
mutable business primary keys are ordinary declared columns referenced by
foreign keys.
"""

from .constraints import Violation, check_database, is_valid
from .core import CoreChange, CoreConstraint, UnsatCore, extract_unsat_core
from .merge import (
    ChangeRecord,
    ColumnMergeEntry,
    Conflict,
    FixedEntry,
    MergePlan,
    Option,
    RowChoiceEntry,
    build_candidate,
    build_merge_plan,
)
from .model import (
    RID_KEY,
    ColumnSpec,
    Database,
    ForeignKey,
    MergeInputError,
    MergeKitError,
    Schema,
    SchemaError,
    TableSchema,
    database_from_records,
    normalize_database,
    records_from_database,
)
from .render import render_report
from .solver import (
    ConflictAnalysis,
    FeasibleCombination,
    MergeReport,
    analyze_plan,
    enumerate_assignments,
    merge_branches,
    merge_snapshots,
    publish_version,
)

__all__ = [
    # model / schema
    "RID_KEY",
    "ColumnSpec",
    "Database",
    "ForeignKey",
    "Schema",
    "SchemaError",
    "TableSchema",
    "MergeKitError",
    "MergeInputError",
    "database_from_records",
    "normalize_database",
    "records_from_database",
    # merge plan
    "ChangeRecord",
    "ColumnMergeEntry",
    "Conflict",
    "FixedEntry",
    "MergePlan",
    "Option",
    "RowChoiceEntry",
    "build_candidate",
    "build_merge_plan",
    # constraints
    "Violation",
    "check_database",
    "is_valid",
    # solving / report
    "ConflictAnalysis",
    "FeasibleCombination",
    "MergeReport",
    "UnsatCore",
    "CoreConstraint",
    "CoreChange",
    "analyze_plan",
    "enumerate_assignments",
    "extract_unsat_core",
    "merge_branches",
    "merge_snapshots",
    "publish_version",
    "render_report",
]

__version__ = "1.0.0"
