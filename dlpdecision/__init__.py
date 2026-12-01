"""dlpdecision —— 企业邮件出站 DLP 离线决策模块。

公开 API 速览
--------------
输入模型:
    Classification, MimePart, MimeTree, DecisionRequest,
    RecipientPolicy, ClientBehavior, ApprovedBody, PublicCopy,
    RequiredBodySpec, CostConfig

分析与求解:
    analyze, Analysis, Violation, SignedUnit
    resolve_references, ReferenceLocation, ReferenceIndex
    build_catalog, Catalog, Action, ActionKind
    apply_actions, verify_outbound, OutboundMessage
    solve, DecisionResult, Plan, QuarantineDecision,
    AdoptionDecision, SignedReplacementDecision

报告与 MIME 互操作:
    render_text, result_to_dict, result_to_json
    parse_mime, to_mime_bytes

典型用法::

    from dlpdecision import (
        MimePart, MimeTree, DecisionRequest, RecipientPolicy,
        ClientBehavior, Classification, solve, render_text,
    )

    tree = MimeTree(root_part)
    request = DecisionRequest(
        tree=tree,
        levels={...},
        recipients=[RecipientPolicy("external", Classification.PUBLIC)],
        clients=[ClientBehavior("outlook", displays=frozenset({...}))],
    )
    result = solve(request)
    print(render_text(result))
"""

from .model import (
    ApprovedBody,
    Classification,
    ClientBehavior,
    CostConfig,
    DecisionRequest,
    MimePart,
    MimeTree,
    PublicCopy,
    RecipientPolicy,
    RequiredBodySpec,
    approved_carrier_uids,
    resolve_required_group,
    strictest,
    tightest_ceiling,
)
from .references import ReferenceIndex, ReferenceLocation, resolve_references
from .analyze import Analysis, SignedUnit, Violation, analyze, compute_exposure, detect_signed_units
from .actions import Action, ActionKind, Catalog, build_catalog
from .transform import OutboundMessage, Verification, apply_actions, verify_outbound
from .solver import (
    AdoptionDecision,
    DecisionResult,
    Plan,
    PlanSummary,
    QuarantineDecision,
    SignedReplacementDecision,
    solve,
)
from .report import render_text, result_to_dict, result_to_json
from .mimeparse import parse_mime, to_mime_bytes

__version__ = "1.0.0"

__all__ = [
    # model
    "Classification",
    "MimePart",
    "MimeTree",
    "DecisionRequest",
    "RecipientPolicy",
    "ClientBehavior",
    "ApprovedBody",
    "PublicCopy",
    "RequiredBodySpec",
    "CostConfig",
    "approved_carrier_uids",
    "resolve_required_group",
    "strictest",
    "tightest_ceiling",
    # references / analysis
    "ReferenceIndex",
    "ReferenceLocation",
    "resolve_references",
    "Analysis",
    "SignedUnit",
    "Violation",
    "analyze",
    "compute_exposure",
    "detect_signed_units",
    # actions / transform / solver
    "Action",
    "ActionKind",
    "Catalog",
    "build_catalog",
    "OutboundMessage",
    "Verification",
    "apply_actions",
    "verify_outbound",
    "AdoptionDecision",
    "DecisionResult",
    "Plan",
    "PlanSummary",
    "QuarantineDecision",
    "SignedReplacementDecision",
    "solve",
    # report / mime
    "render_text",
    "result_to_dict",
    "result_to_json",
    "parse_mime",
    "to_mime_bytes",
    "__version__",
]
