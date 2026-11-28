"""``stackplan`` -- stack reservation analysis for cooperating embedded tasks.

The analyzer replays a finite switching trace against a static call
description and reports the maximum occupied stack memory (running stacks plus
every still-live paused stack) and, for that instant, which frames contribute
the bytes.  See ``README.md`` for the model and the public API.
"""

from .analyzer import (
    RETAINED_AREA,
    RUN_AREA,
    Analysis,
    Checkpoint,
    Frame,
    Peak,
    TaskCheckpoint,
    TaskSummary,
    analyze,
)
from .description import (
    CALLBACK,
    NORMAL,
    TAIL,
    CallSite,
    CallSpec,
    Description,
    make_description,
)
from .errors import (
    CallbackBranchConflict,
    FrameDepthOverflow,
    InvalidDescriptionError,
    InvalidEventError,
    OccupancyAssertionError,
    ScheduleError,
    StackPlanError,
    StackUnderflow,
    TaskStateError,
)
from .events import Event, parse_events

__all__ = [
    "analyze",
    "Analysis",
    "Checkpoint",
    "Frame",
    "Peak",
    "TaskCheckpoint",
    "TaskSummary",
    "CallSpec",
    "CallSite",
    "Description",
    "make_description",
    "NORMAL",
    "TAIL",
    "CALLBACK",
    "RUN_AREA",
    "RETAINED_AREA",
    "Event",
    "parse_events",
    "StackPlanError",
    "InvalidDescriptionError",
    "InvalidEventError",
    "StackUnderflow",
    "FrameDepthOverflow",
    "TaskStateError",
    "ScheduleError",
    "CallbackBranchConflict",
    "OccupancyAssertionError",
]

__version__ = "1.0.0"
