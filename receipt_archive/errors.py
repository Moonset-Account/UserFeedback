"""Error types raised while parsing an archive manifest."""

from __future__ import annotations


class ArchiveError(ValueError):
    """Base class for problems with the submitted archive data."""


class ParseError(ArchiveError):
    """A manifest entry could not be understood.

    Raised for malformed timestamps, unknown zone names, non-positive
    windows, bad pattern syntax and structurally invalid records.  The
    message always names the offending location so an archivist can fix
    the source document.
    """

    def __init__(self, message: str, *, path: str | None = None) -> None:
        self.path = path
        super().__init__(f"{path}: {message}" if path else message)
