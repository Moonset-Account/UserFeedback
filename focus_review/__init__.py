"""Original-image order review for a forensic autofocus-motor roll.

Public entry points::

    from focus_review import ReviewInput, StepRecord, ShutterRecord, PhotoRecord
    from focus_review import review, recompute_lens_trajectory

    result = review(inp)
    for attr in result.attributions:
        print(attr.photo_id, attr.possible_shutters, attr.unique)
        if attr.unique:
            traj = attr.trajectory  # recomputable LensTrajectory
"""

from .backlash import (
    BacklashSimulator,
    hand_check,
    recompute_lens_trajectory,
    replay_timeline,
)
from .model import (
    LensTrajectory,
    OrderEntry,
    OrderReview,
    PhotoAttribution,
    PhotoRecord,
    ReviewError,
    ReviewInput,
    ReviewResult,
    ShutterRecord,
    ShutterState,
    SolutionSummary,
    StepRecord,
    TrajectoryPoint,
)
from .solver import review, time_window_candidates

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "ReviewError",
    "StepRecord",
    "ShutterRecord",
    "PhotoRecord",
    "ReviewInput",
    "TrajectoryPoint",
    "ShutterState",
    "LensTrajectory",
    "PhotoAttribution",
    "SolutionSummary",
    "OrderEntry",
    "OrderReview",
    "ReviewResult",
    "review",
    "recompute_lens_trajectory",
    "replay_timeline",
    "BacklashSimulator",
    "hand_check",
    "time_window_candidates",
]
