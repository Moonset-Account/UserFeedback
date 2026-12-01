"""Set reconciliation module for two message brokers.

The package implements the digest-based, bucketed, three-cell reconciliation
described in the task statement:

* message ids are assigned to buckets by a shared known rule;
* every distinct id is written into three distinct cells inside its bucket
  by a shared mapping; each cell keeps a signed count, an XOR of ids and an
  XOR of independent per-id check values;
* two fixed-size summaries are subtracted cell-wise; a cell with count
  ``+1/-1`` whose id-XOR and check-XOR both match a single candidate lets the
  decoder peel one provisional difference and subtract its impact from all
  three cells of that id;
* each bucket additionally carries a list digest that is unique over the
  round's finite candidate set; after the cell table is zeroed the provisional
  result is checked against that digest at bucket level;
* when peeling stalls or the bucket digest disagrees, exact detail is
  requested only for the affected buckets;
* round ids and persistent checkpoints let a late detail response for an old
  round still produce the same final add/remove sets as an exact detail
  exchange.

Only the Python standard library is used.
"""

from .errors import (
    ReconcileError,
    ConfigError,
    CodecError,
    CheckpointError,
    UnknownRoundError,
    RoundNotFinalizedError,
    DetailProtocolError,
    ProvisionalConflict,
)
from .hashing import MASK64, splitmix64, default_check, canonical_dumps
from .round_id import RoundId, RoundIdError
from .config import (
    ReconcileConfig,
    ModuloBucketRule,
    HashBucketRule,
    HashThreeCellMapping,
    ConstantThreeCellMapping,
    ExplicitThreeCellMapping,
)
from .digest import ListDigest
from .celltable import Cell, DeltaCell, BucketTable, build_bucket_table, build_summary, group_candidates
from .messages import SummaryMessage, BucketSummary, DetailRequest, DetailResponse
from .codec import encode_summary, decode_summary
from .decoder import (
    ProvisionalBook,
    ProvisionalEntry,
    PeelStep,
    BucketDecodeResult,
    subtract_cells,
    decode_bucket,
    review_bucket,
    exact_bucket_diff,
)
from .checkpoint import (
    RoundCheckpoint,
    BucketCheckpoint,
    CheckpointStore,
    MemoryCheckpointStore,
    JsonCheckpointStore,
    PHASE_INIT,
    PHASE_SUMMARY_RECEIVED,
    PHASE_PEELED,
    PHASE_AWAIT_DETAILS,
    PHASE_DETAILS_PARTIAL,
    PHASE_FINALIZED,
)
from .session import (
    BucketRuntime,
    BucketReport,
    ReconcileReport,
    FinalDiff,
    STATUS_PENDING,
    STATUS_VERIFIED,
    STATUS_NEEDS_DETAILS,
    STATUS_DETAILS_APPLIED,
)
from .endpoint import ReconciliationEndpoint, ReconcileOutcome, reconcile_sets

__version__ = "1.0.0"

__all__ = [
    # errors
    "ReconcileError", "ConfigError", "CodecError", "CheckpointError",
    "UnknownRoundError",
    "RoundNotFinalizedError", "DetailProtocolError", "ProvisionalConflict",
    # hashing / ids
    "MASK64", "splitmix64", "default_check", "canonical_dumps",
    "RoundId", "RoundIdError",
    # configuration
    "ReconcileConfig", "ModuloBucketRule", "HashBucketRule",
    "HashThreeCellMapping", "ConstantThreeCellMapping",
    "ExplicitThreeCellMapping",
    # digests / tables / messages / codec
    "ListDigest", "Cell", "DeltaCell", "BucketTable",
    "build_bucket_table", "build_summary", "group_candidates",
    "SummaryMessage", "BucketSummary", "DetailRequest", "DetailResponse",
    "encode_summary", "decode_summary",
    # decoding / review
    "ProvisionalBook", "ProvisionalEntry", "PeelStep", "BucketDecodeResult",
    "subtract_cells", "decode_bucket", "review_bucket", "exact_bucket_diff",
    # checkpoint
    "RoundCheckpoint", "BucketCheckpoint", "CheckpointStore",
    "MemoryCheckpointStore", "JsonCheckpointStore",
    "PHASE_INIT", "PHASE_SUMMARY_RECEIVED", "PHASE_PEELED",
    "PHASE_AWAIT_DETAILS", "PHASE_DETAILS_PARTIAL", "PHASE_FINALIZED",
    # session / endpoint
    "BucketRuntime", "BucketReport", "ReconcileReport", "FinalDiff",
    "STATUS_PENDING", "STATUS_VERIFIED", "STATUS_NEEDS_DETAILS",
    "STATUS_DETAILS_APPLIED",
    "ReconciliationEndpoint", "ReconcileOutcome", "reconcile_sets",
    "__version__",
]
