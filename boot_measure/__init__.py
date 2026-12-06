"""boot_measure — 启动度量上送复核模块.

Verify device-uploaded cold-boot measurements by replaying ordered events
against per-library/per-register chains and classifying signed checkpoints
as match / mismatch / insufficient evidence.

Public API::

    from boot_measure import verify_boot, verify_boot_batch, BootInput
    from boot_measure import Verdict, EventKind, BootVerificationError

The package uses only the Python standard library.
"""

from .encoding import BootVerificationError, parse_hex, parse_signoff, to_hex
from .model import (
    Checkpoint,
    CheckpointResult,
    CoordinateResult,
    EffectRecord,
    EffectStatus,
    Event,
    EventKind,
    EventRecord,
    GapFinding,
    LibrarySpec,
    BootInput,
    VerificationReport,
    Verdict,
    normalize_libraries,
)
from .verifier import ReplayEngine, verify_boot, verify_boot_batch

__version__ = "1.0.0"

__all__ = [
    "verify_boot",
    "verify_boot_batch",
    "ReplayEngine",
    "BootInput",
    "LibrarySpec",
    "Event",
    "Checkpoint",
    "VerificationReport",
    "CheckpointResult",
    "CoordinateResult",
    "EventRecord",
    "EffectRecord",
    "GapFinding",
    "Verdict",
    "EventKind",
    "EffectStatus",
    "BootVerificationError",
    "parse_hex",
    "parse_signoff",
    "to_hex",
    "normalize_libraries",
    "__version__",
]
