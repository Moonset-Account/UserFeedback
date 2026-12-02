"""Bootstrap verifier for finite, table-driven build generations.

The package models seeds as finite byte-string snapshots, a stage dependency
graph whose stages read the *previous completed generation*, and finite
transformation tables.  It detects raw-state cycles, projects artifacts through
release metadata policies, and compares both eventual public outputs and
round-by-round public trajectories.

The implementation uses only the Python standard library and targets
Python 3.11.
"""

from .api import VerificationReport, verify_bootstrap, verify_task
from .canonical import (
    JsonStripMetadataNormalizer,
    ReleasePolicy,
    identity_normalizer,
    strip_json_metadata,
)
from .comparison import Divergence, first_divergence, compare_runs
from .engine import SeedAnalysis, VerifyOptions, analyze_seed, public_snapshots_equal
from .errors import (
    BootstrapVerifierError,
    CanonicalizationError,
    GraphValidationError,
    MissingArtifactError,
    SeedValidationError,
    TransformLookupError,
    VerificationLimitError,
)
from .loader import VerificationTask, load_task, task_from_dict
from .models import (
    BuildGraph,
    CycleInfo,
    Seed,
    Stage,
    TransformTable,
    byte_fingerprint,
    state_key,
    to_bytes,
)
from .report import SeedReport

__version__ = "1.0.0"

__all__ = [
    "BuildGraph",
    "CycleInfo",
    "Divergence",
    "JsonStripMetadataNormalizer",
    "ReleasePolicy",
    "Seed",
    "SeedAnalysis",
    "SeedReport",
    "Stage",
    "TransformTable",
    "VerificationReport",
    "VerificationTask",
    "VerifyOptions",
    "analyze_seed",
    "byte_fingerprint",
    "compare_runs",
    "first_divergence",
    "identity_normalizer",
    "load_task",
    "public_snapshots_equal",
    "strip_json_metadata",
    "state_key",
    "task_from_dict",
    "to_bytes",
    "verify_bootstrap",
    "verify_task",
    "BootstrapVerifierError",
    "CanonicalizationError",
    "GraphValidationError",
    "MissingArtifactError",
    "SeedValidationError",
    "TransformLookupError",
    "VerificationLimitError",
]
