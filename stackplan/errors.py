"""Exception hierarchy for :mod:`stackplan`."""


class StackPlanError(Exception):
    """Base class for every error raised by the analyzer."""


class InvalidDescriptionError(StackPlanError):
    """A static call description is malformed (bad sizes, missing branches...)."""


class InvalidEventError(StackPlanError):
    """A trace event has an invalid payload (unknown type, negative size...)."""


class StackUnderflow(StackPlanError):
    """An event tried to pop or overwrite a frame on an empty stack."""


class FrameDepthOverflow(StackPlanError):
    """A normal call would exceed the explicit recursion depth bound."""


class TaskStateError(StackPlanError):
    """An event is not legal for the current state of its task."""


class ScheduleError(StackPlanError):
    """More than one task would run at the same time (single-core scheduler)."""


class CallbackBranchConflict(StackPlanError):
    """Two different branches of the same callback were live at the same time."""


class OccupancyAssertionError(StackPlanError):
    """An ``expect`` event measured a different occupancy than it asserted."""
