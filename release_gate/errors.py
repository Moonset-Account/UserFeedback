"""Domain errors for the pre-release visibility gate."""


class GateValidationError(ValueError):
    """Raised when a state machine, classification or test sequence is invalid."""


class GateSimError(RuntimeError):
    """Raised when a simulation step references an unknown label."""
