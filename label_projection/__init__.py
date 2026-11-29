"""Deterministic augmentation geometry and interval-label projection.

The module answers one question precisely:

    Given a sample's *original* time base, a stretch plan, a retained
    window and a frame-alignment rule, where exactly do the original
    interval labels land in the augmented frame grid, and which frames are
    padding rather than signal?

Design constraints that shape the implementation
------------------------------------------------

* Everything is computed in integer nanoseconds.  Float seconds would make
  boundary cases (a label ending exactly on a frame edge) depend on
  floating-point rounding, and the whole point of the module is that a
  label that is "exactly at the boundary" is classified reproducibly.
* Per-sample time bases are never merged.  Different samples in a batch can
  have different sample rates; each sample is first mapped from its own
  native sample grid to its own nanosecond timeline, and only the final
  step converts to a common frame grid.  See :func:`project_sample`.
* Randomness is explicit.  An :class:`AugmentPlan` is produced from a seed
  and is a pure value object; re-running the same plan on the same sample
  returns identical results.  See :func:`make_plan`.
* Truncation and narrowing are not errors.  When the retained window cuts
  a label, the projected interval records the original source interval so
  the information needed to reconstruct/label the clipped piece is not
  lost.  See :class:`ProjectedLabel`.
* Padding is a first-class output, not a sentinel in the label space.  It
  is emitted as a separate boolean frame mask.  See
  :class:`ProjectionResult`.
"""

from .core import (
    AlignmentRule,
    AugmentPlan,
    FrameLabel,
    Label,
    ProjectedLabel,
    ProjectionResult,
    Sample,
    SampleAugmentation,
    SpeedPiece,
    StretchSegment,
    augment_sample,
    derive_seed,
    make_plan,
    make_plans,
    project_batch,
    project_sample,
    to_frames,
)
from .errors import (
    InvalidLabelError,
    InvalidPlanError,
    InvalidSampleError,
    ProjectionError,
)

__all__ = [
    "AlignmentRule",
    "AugmentPlan",
    "FrameLabel",
    "InvalidLabelError",
    "InvalidPlanError",
    "InvalidSampleError",
    "Label",
    "ProjectedLabel",
    "ProjectionError",
    "ProjectionResult",
    "Sample",
    "SampleAugmentation",
    "SpeedPiece",
    "StretchSegment",
    "augment_sample",
    "derive_seed",
    "make_plan",
    "make_plans",
    "project_batch",
    "project_sample",
    "to_frames",
]

__version__ = "1.0.0"
