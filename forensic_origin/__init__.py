"""Exact evidence calculation for shared-origin audio segments.

See :mod:`forensic_origin.core` for the model and public API.
"""

from .core import (
    EvidenceModel,
    EvidenceResult,
    ForensicOriginError,
    Segment,
    Source,
    ValidationError,
    ZeroEvidenceError,
    compute_evidence,
)

__all__ = [
    "EvidenceModel",
    "EvidenceResult",
    "ForensicOriginError",
    "Segment",
    "Source",
    "ValidationError",
    "ZeroEvidenceError",
    "compute_evidence",
]

__version__ = "1.0.0"
