"""Errors raised for malformed duty-plan scenarios."""


class ScenarioError(ValueError):
    """The scenario definition is invalid or internally inconsistent."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message
