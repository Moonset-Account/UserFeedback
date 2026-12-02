"""screen_replay — forensic reconstruction of on-screen document visibility.

The library consumes sealed browser lifecycle events and window-manager
records and answers, per document instance:

* when pixels were provably displayed (maximal continuous segments);
* how the visible pixel area changed within each segment and which sealed
  events caused the change;
* when visibility is provably zero, and why;
* when the sealed records do not allow a decision (explicit recording gaps,
  missing window geometry, dangling tabs).

Public API
----------

.. autoclass:: Rect
.. autoclass:: ReplayError
.. autoclass:: Recording
.. autofunction:: load_records
.. autofunction:: build_recording
.. autoclass:: ReplayEngine
.. autofunction:: replay
.. autoclass:: ReplayResult
.. autoclass:: DocumentReport
.. autoclass:: VisibleSegment
.. autoclass:: AreaInterval
.. autoclass:: UndeterminableInterval
.. autoclass:: InvisibleInterval
.. autoclass:: Lifecycle
"""

from .engine import (
    AreaInterval,
    DocumentReport,
    InvisibleInterval,
    LifecycleTransition,
    ReplayEngine,
    ReplayResult,
    UndeterminableInterval,
    VisibleSegment,
    replay,
)
from .geometry import Rect, ReplayError, visible_area
from .loader import Recording, build_recording, load_records
from .model import Event, Gap, Lifecycle

__all__ = [
    "AreaInterval",
    "DocumentReport",
    "Event",
    "Gap",
    "InvisibleInterval",
    "Lifecycle",
    "LifecycleTransition",
    "Rect",
    "Recording",
    "ReplayEngine",
    "ReplayError",
    "ReplayResult",
    "UndeterminableInterval",
    "VisibleSegment",
    "build_recording",
    "load_records",
    "replay",
    "visible_area",
]

__version__ = "1.0.0"
