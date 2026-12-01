"""pipeorch -- Python experiment orchestration for release-pipeline fault trees.

Public API overview
-------------------
Model inputs:
    BuildConfig, ImageStartTime, FaultCondition, ForbiddenPattern, Instance,
    BuildStatus, Observation, NORMAL_ID

Analysis:
    build_outcome_matrix, equivalence_classes, observability_report,
    condition_matches, pattern_matches, OutcomeMatrix, EquivalenceClass

Cost/scheduling:
    time_round, all_batches, RoundTiming, SlotTiming

Solver:
    solve, SolveResult, DecisionNode, LeafNode, Diagnosis, SolveStats,
    render_tree, tree_to_dict

Verification:
    replay, ReplayReport, LeafTrace, RoundTrace

Runtime:
    Orchestrator, SyntheticRunner, BuildRunner, BuildContext,
    ExecutionRecord, RoundExecution, SlotExecution, run_synthetic

Typical usage::

    from pipeorch import (
        BuildConfig, ImageStartTime, FaultCondition, ForbiddenPattern,
        Instance, solve, replay,
    )

    inst = Instance(
        configs=[BuildConfig("c0", {"os": "linux", "cc": "gcc"}, "img-gcc",
                             build_time=1.0), ...],
        conditions=[FaultCondition("f1", {"cc": "gcc", "opt": "on"})],
        image_times={"img-gcc": ImageStartTime(cold=100, hot=10), ...},
        forbidden=[ForbiddenPattern({"os": "linux", "cc": "gcc", "opt": "lto"})],
    )
    result = solve(inst)
    report = replay(result)
    print(result.render())
    print(report.summary())
"""

from .cost import (
    RoundTiming,
    SlotTiming,
    all_batches,
    slot_duration,
    time_round,
)
from .matrix import (
    EquivalenceClass,
    ObservabilityReport,
    OutcomeMatrix,
    build_outcome_matrix,
    class_index,
    equivalence_classes,
    observability_report,
)
from .model import (
    MAX_CONFIGS,
    MAX_CONDITIONS,
    MAX_LITERALS,
    MAX_ROUNDS,
    MAX_SLOTS,
    NORMAL_ID,
    BuildConfig,
    BuildStatus,
    FaultCondition,
    ForbiddenPattern,
    ImageStartTime,
    Instance,
    InstanceValidationError,
    Observation,
    condition_matches,
    pattern_matches,
)
from .runtime import (
    BuildContext,
    BuildRunner,
    ExecutionRecord,
    Orchestrator,
    RoundExecution,
    SlotExecution,
    SyntheticRunner,
    run_synthetic,
)
from .solver import (
    DecisionNode,
    Diagnosis,
    LeafNode,
    SolveResult,
    SolveStats,
    render_tree,
    solve,
    tree_to_dict,
)
from .verify import (
    LeafTrace,
    ReplayReport,
    RoundTrace,
    replay,
)

__version__ = "1.0.0"

__all__ = [
    # constants
    "MAX_CONFIGS", "MAX_CONDITIONS", "MAX_LITERALS", "MAX_ROUNDS", "MAX_SLOTS",
    "NORMAL_ID", "__version__",
    # model
    "BuildConfig", "BuildStatus", "FaultCondition", "ForbiddenPattern",
    "ImageStartTime", "Instance", "InstanceValidationError", "Observation",
    "condition_matches", "pattern_matches",
    # matrix
    "OutcomeMatrix", "EquivalenceClass", "ObservabilityReport",
    "build_outcome_matrix", "equivalence_classes", "class_index",
    "observability_report",
    # cost
    "RoundTiming", "SlotTiming", "all_batches", "slot_duration", "time_round",
    # solver
    "solve", "SolveResult", "SolveStats", "DecisionNode", "LeafNode",
    "Diagnosis", "render_tree", "tree_to_dict",
    # verify
    "replay", "ReplayReport", "LeafTrace", "RoundTrace",
    # runtime
    "Orchestrator", "SyntheticRunner", "BuildRunner", "BuildContext",
    "ExecutionRecord", "RoundExecution", "SlotExecution", "run_synthetic",
]
