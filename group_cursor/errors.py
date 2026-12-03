"""Exception hierarchy shared by the store and the grouped cursor."""


class CursorError(Exception):
    """Base class for grouped-cursor errors."""


class BookmarkError(CursorError):
    """A bookmark is malformed or does not fit the requested resume."""


class SnapshotError(CursorError):
    """A snapshot is not available from the store it is being used with."""


class FilterMismatch(BookmarkError):
    """Resuming with filters different from the ones a bookmark was bound to."""
