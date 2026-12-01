"""Virtual job-control layer: background IO, stop/continue, orphan groups.

Public API::

    from jobctl import Session, Event, SpecError, replay

    session = Session(spec)              # build from a session document
    observations = session.run(events)   # list of per-event snapshots
    observation = session.apply(event)   # one event at a time

See ``jobctl.model`` for the full state machine and ``README.md`` for the
input/output document formats.
"""

from .model import (
    EXITED,
    MIXED,
    RUNNING,
    SIGCONT,
    SIGHUP,
    SIGTTIN,
    SIGTTOU,
    SIGTSTP,
    STOPPED,
    Event,
    GroupSpec,
    ProcessSpec,
    Session,
    SpecError,
    describe_event,
)
from .replay import replay, replay_document

__all__ = [
    "Session",
    "Event",
    "SpecError",
    "GroupSpec",
    "ProcessSpec",
    "describe_event",
    "replay",
    "replay_document",
    "RUNNING",
    "STOPPED",
    "MIXED",
    "EXITED",
    "SIGTSTP",
    "SIGTTIN",
    "SIGTTOU",
    "SIGCONT",
    "SIGHUP",
]

__version__ = "1.0.0"
