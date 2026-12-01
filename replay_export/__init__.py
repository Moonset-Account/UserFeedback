"""Whiteboard replay export library.

Public entry points:

* :class:`VersionTree`, :class:`VersionNode`, :class:`GridSpec`,
  :class:`Stroke`, :class:`BrushOperation`, :class:`EraseOperation`
* :class:`PublicationPolicy` for source-stroke revocation
* :func:`compile_publication` for permission-filtered replay
* :class:`ByteCostTable` and :func:`optimize_expression`
* :func:`build_archive`, :func:`decode_archive`, :func:`verify_archive`
* :func:`export_publication` end-to-end workflow
"""

from .archive import (
    DecodedArchive,
    VerificationReport,
    archive_from_json,
    archive_to_json,
    build_archive,
    decode_archive,
    verify_archive,
    write_archive,
)
from .codec import CoordinateCodec, decode_coordinates, encode_coordinates
from .costs import ByteCostTable, default_cost_table
from .exporter import ExportResult, ExportVerificationError, export_publication
from .model import (
    BrushOperation,
    DotMatrix,
    EraseOperation,
    GridSpec,
    Pixel,
    PublicationPolicy,
    Stroke,
    VersionNode,
    VersionTree,
)
from .optimizer import (
    OptimizationResult,
    build_plan,
    optimize_expression,
    topological_version_ids,
)
from .player import BranchPlayer
from .plan import (
    MODE_DELTA,
    MODE_INHERIT,
    MODE_KEYFRAME,
    ExpressionPlan,
)
from .replay import (
    CanvasState,
    CompiledPublication,
    EraseHit,
    PublicBrushStep,
    PublicEraseStep,
    PublicRedactedStep,
    ReplayResult,
    apply_public_step,
    compile_publication,
    replay_tree,
)

__version__ = "1.0.0"

__all__ = [
    "BranchPlayer",
    "BrushOperation",
    "ByteCostTable",
    "CanvasState",
    "CoordinateCodec",
    "CompiledPublication",
    "DecodedArchive",
    "DotMatrix",
    "EraseHit",
    "EraseOperation",
    "ExportResult",
    "ExportVerificationError",
    "ExpressionPlan",
    "GridSpec",
    "MODE_DELTA",
    "MODE_INHERIT",
    "MODE_KEYFRAME",
    "OptimizationResult",
    "Pixel",
    "PublicationPolicy",
    "PublicBrushStep",
    "PublicEraseStep",
    "PublicRedactedStep",
    "ReplayResult",
    "Stroke",
    "VerificationReport",
    "VersionNode",
    "VersionTree",
    "apply_public_step",
    "archive_from_json",
    "archive_to_json",
    "build_archive",
    "build_plan",
    "compile_publication",
    "decode_archive",
    "decode_coordinates",
    "default_cost_table",
    "encode_coordinates",
    "export_publication",
    "optimize_expression",
    "replay_tree",
    "topological_version_ids",
    "verify_archive",
    "write_archive",
]
