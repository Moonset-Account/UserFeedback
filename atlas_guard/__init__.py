"""atlas_guard -- pre-release atlas layout verification and repair.

Public API::

    from atlas_guard import (
        Rect, Affine2D, Fraction,
        Layout, LevelSpec, Placement, SampleSpec, FreeRect, ReplicaBand,
        WeightRange, load_layout,
        verify_layout, check_acceptance, evaluate_mip_pair,
        solve_repair, repair_layout, simulate, generate_candidates,
    )

Typical flow::

    layout = load_layout("scenario.json")
    report = verify_layout(layout)
    print(report.render_text())
    plan = solve_repair(layout, report)
    print(plan.render_text())
"""

from fractions import Fraction

from .geometry import (
    Affine2D,
    Corner,
    Footprint,
    Rect,
    bilinear_footprint,
    clamp_cell_to_rect,
    frac_str,
    mirror_cell_to_rect,
    rat,
    repeat_cell_to_rect,
)
from .model import (
    EDGE_CLAMP,
    EDGE_DIRECT,
    EDGE_MIRROR,
    EDGE_REPLICATE_BAND,
    EDGE_REPEAT,
    FreeRect,
    Layout,
    LevelSpec,
    Placement,
    ReplicaBand,
    SampleSpec,
    WeightRange,
    dump_layout,
    load_layout,
    normalize_edge_rule,
)
from .repair import (
    Action,
    RepairPlan,
    apply_plan,
    generate_candidates,
    repair_layout,
    simulate,
    solve_repair,
)
from .verify import (
    AcceptanceVerdict,
    Finding,
    VerificationReport,
    check_acceptance,
    classify_cell,
    evaluate_mip_pair,
    evaluate_sample_level,
    mip_pair_weights,
    verify_layout,
)

__version__ = "1.0.0"

__all__ = [
    # geometry
    "Affine2D", "Corner", "Footprint", "Rect", "Fraction",
    "bilinear_footprint", "clamp_cell_to_rect", "frac_str",
    "mirror_cell_to_rect", "rat", "repeat_cell_to_rect",
    # model
    "EDGE_CLAMP", "EDGE_DIRECT", "EDGE_MIRROR", "EDGE_REPLICATE_BAND",
    "EDGE_REPEAT", "FreeRect", "Layout", "LevelSpec", "Placement",
    "ReplicaBand", "SampleSpec", "WeightRange", "dump_layout",
    "load_layout", "normalize_edge_rule",
    # verify
    "AcceptanceVerdict", "Finding", "VerificationReport",
    "check_acceptance", "classify_cell", "evaluate_mip_pair",
    "evaluate_sample_level", "mip_pair_weights", "verify_layout",
    # repair
    "Action", "RepairPlan", "apply_plan", "generate_candidates",
    "repair_layout", "simulate", "solve_repair",
    # meta
    "__version__",
]
