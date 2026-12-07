"""reel_audit — film-strip ordering audit library.

Public API
----------
Data classes:
    ReelSpec, Strip, Identity, Placement, Evidence, AuditReport
Orientation constants:
    FORWARD, REVERSE
Entry point:
    audit(reel, strips) -> AuditReport
Errors:
    AuditError
"""

from .audit import audit
from .errors import AuditError
from .models import (
    FORWARD,
    REVERSE,
    AuditReport,
    Evidence,
    Identity,
    Placement,
    ReelSpec,
    Strip,
)

__all__ = [
    "audit",
    "AuditError",
    "FORWARD",
    "REVERSE",
    "ReelSpec",
    "Strip",
    "Identity",
    "Placement",
    "Evidence",
    "AuditReport",
]
