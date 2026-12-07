"""Domain-level errors for the reel ordering audit library."""


class AuditError(ValueError):
    """Raised when reel/strip input data is structurally invalid.

    It is a :class:`ValueError` subclass so callers can catch either type.
    Infeasible audits do *not* raise: they are reported via ``AuditReport``.
    """


__all__ = ["AuditError"]
