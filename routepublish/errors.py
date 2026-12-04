"""Exceptions for the route-map publishing library."""

from __future__ import annotations


class RoutePublishError(Exception):
    """Base class for all library errors."""


class RouteDataError(RoutePublishError):
    """Input network data is invalid (unknown references, negative times, ...)."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("Invalid route data:\n  - " + "\n  - ".join(self.problems))


class VerificationError(RoutePublishError):
    """The published public graph disagrees with the original graph."""

    def __init__(self, report):  # noqa: ANN001 - report type avoided for cycles
        self.report = report
        failed = [c for c in report.ticket_checks if not c.matched]
        detail = "; ".join(
            f"{c.ticket_class}: {len(c.mismatches)} mismatch(es)" for c in failed
        )
        super().__init__(f"Public graph verification failed: {detail}")


class PrivacyLeakError(RoutePublishError):
    """A public artifact contains confidential internal-location tokens."""

    def __init__(self, leaks):  # noqa: ANN001
        self.leaks = list(leaks)
        super().__init__(
            "Confidential tokens found in public output: "
            + ", ".join(str(leak) for leak in self.leaks[:10])
        )
