"""Exception types raised by :mod:`label_projection`."""


class ProjectionError(ValueError):
    """Base class for all validation/geometry errors in this package."""


class InvalidSampleError(ProjectionError):
    """A sample description is internally inconsistent."""


class InvalidPlanError(ProjectionError):
    """An augmentation plan is internally inconsistent."""


class InvalidLabelError(ProjectionError):
    """An interval label is malformed (e.g. negative extent)."""
